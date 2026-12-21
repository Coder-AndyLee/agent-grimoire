"""CLI and DSP checks using only synthetic MIDI in isolated directories."""
import json
import os
from pathlib import Path
import subprocess
import sys

import mido
import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from scipy.signal import resample_poly


SCRIPT = Path(__file__).resolve().parents[1] / "render_audio.py"


def score(folder, velocities=(60, 90), ticks=960, pitches=(69, 57)):
    midi = mido.MidiFile(type=1, ticks_per_beat=480)
    midi.add_track().append(mido.MetaMessage("set_tempo", tempo=500000))
    for channel, pitch in enumerate(pitches):
        track = midi.add_track()
        for velocity in velocities:
            track.append(mido.Message("note_on", channel=channel, note=pitch,
                                      velocity=velocity))
            track.append(mido.Message("note_off", channel=channel, note=pitch, time=ticks))
    midi.save(folder / "in.mid")


def run(folder, *options, synth=True, expected=0):
    cmd = [sys.executable, str(SCRIPT), "--midi", "in.mid", "--out", "matched.wav",
           "--json", *options]
    if synth:
        cmd.append("--test-synth")
    result = subprocess.run(cmd, cwd=folder, text=True, capture_output=True,
                            env=dict(os.environ, HOME=str(folder), MUSIC_STUDIO_SF2="", PATH=""))
    assert result.returncode == expected, result.stderr + result.stdout
    report = json.loads(result.stdout)
    assert report["status"] == ("OK" if expected == 0 else "BLOCKED")
    return report


def measure(path, metrics, ceiling=-1.0):
    info = sf.info(path)
    assert (info.format, info.subtype, info.samplerate) == ("WAV", "PCM_24", 48000)
    audio, rate = sf.read(path)
    actual = pyln.Meter(rate).integrated_loudness(audio)
    peak = 20 * np.log10(np.max(np.abs(resample_poly(audio, 4, 1, axis=0))))
    assert peak <= ceiling
    assert metrics["true_peak_dbtp"] == pytest.approx(peak, abs=1e-5)
    assert metrics["actual_lufs"] == pytest.approx(actual, abs=1e-5)
    return actual, audio


def test_matched_group_and_raw_dynamics(tmp_path):
    matched, raw = [], []
    for index, velocities in enumerate([(12, 24), (64, 64), (60, 120)]):
        folder = tmp_path / str(index)
        folder.mkdir()
        score(folder, velocities)
        report = run(folder, "--also-raw", "raw.wav")
        level, audio = measure(folder / "matched.wav", report["matched"])
        original, samples = measure(folder / "raw.wav", report["raw"])
        matched.append(level)
        raw.append(original)
        assert report["matched"]["target_lufs"] == -18
        assert not report["matched"]["peak_limited"]
        assert level == pytest.approx(-18, abs=0.1)
        assert report["raw"]["gain_db"] == 0
        assert audio.shape == samples.shape == (96000, 2)
        for version in (audio, samples):
            first, last = np.split(version, 2)
            ratio = np.sqrt(np.mean(last**2) / np.mean(first**2))
            assert ratio == pytest.approx(velocities[1] / velocities[0], abs=1e-4)
    assert max(matched) - min(matched) <= 0.5
    assert raw[2] - raw[0] == pytest.approx(20 * np.log10(5), abs=0.01)


def test_peak_backoff_is_one_linear_gain(tmp_path):
    score(tmp_path)
    report = run(tmp_path, "--target-lufs", "0", "--also-raw", "raw.wav")
    metrics = report["matched"]
    level, audio = measure(tmp_path / "matched.wav", metrics)
    original, samples = measure(tmp_path / "raw.wav", report["raw"])
    assert metrics["peak_limited"] and metrics["target_lufs"] == 0
    assert -1.05 < metrics["true_peak_dbtp"] <= -1
    assert level < 0
    assert level - original == pytest.approx(metrics["gain_db"], abs=0.001)
    np.testing.assert_allclose(audio, samples * 10 ** (metrics["gain_db"] / 20), atol=1e-6)


def test_raw_also_protected(tmp_path):
    score(tmp_path, (127,), pitches=(69,) * 6)
    report = run(tmp_path, "--also-raw", "raw.wav", "--max-true-peak", "-3")
    assert report["source_true_peak_dbtp"] > 0
    assert report["raw"]["peak_limited"] and report["raw"]["gain_db"] < 0
    measure(tmp_path / "raw.wav", report["raw"], -3)


@pytest.mark.parametrize("missing", ["unset", "SoundFont", "fluidsynth"])
def test_no_silent_fallback(tmp_path, missing):
    score(tmp_path)
    if missing == "fluidsynth":
        (tmp_path / "local.sf2").touch()
    options = [] if missing == "unset" else ["--soundfont", "local.sf2"]
    report = run(tmp_path, *options, synth=False, expected=2)
    assert ("fluidsynth" if missing == "fluidsynth" else "SoundFont") in report["error"]
    assert not (tmp_path / "matched.wav").exists()


def test_short_keeps_duration(tmp_path):
    score(tmp_path, (90,), ticks=96)
    report = run(tmp_path, "--sample-rate", "44100", "--target-lufs", "-22")
    info = sf.info(tmp_path / "matched.wav")
    assert (info.frames, info.samplerate) == (4410, 44100)
    assert report["matched"]["actual_lufs"] == pytest.approx(-22, abs=0.1)


def test_silent_is_blocked(tmp_path):
    score(tmp_path, (0,))
    run(tmp_path, "--also-raw", "raw.wav", expected=2)
    assert not list(tmp_path.glob("*.wav"))


@pytest.mark.parametrize("options", [
    ("--out", "in.mid"), ("--also-raw", "./matched.wav"), ("--also-raw", "in.mid"),
])
def test_conflict_preserves_input(tmp_path, options):
    score(tmp_path)
    original = (tmp_path / "in.mid").read_bytes()
    report = run(tmp_path, *options, expected=2)
    assert "conflict" in report["error"]
    assert (tmp_path / "in.mid").read_bytes() == original
    assert not list(tmp_path.glob("*.wav"))


@pytest.mark.parametrize("existing", ["matched.wav", "raw.wav"])
def test_existing_output_is_preserved(tmp_path, existing):
    score(tmp_path)
    (tmp_path / existing).write_bytes(b"older take")
    run(tmp_path, "--also-raw", "raw.wav", expected=2)
    assert (tmp_path / existing).read_bytes() == b"older take"
    assert list(tmp_path.glob("*.wav")) == [tmp_path / existing]


def test_output_extension(tmp_path):
    score(tmp_path)
    run(tmp_path, "--out", "other.mid", expected=2)
    assert not (tmp_path / "other.mid").exists()
