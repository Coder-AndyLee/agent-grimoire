"""Render one MIDI to a matched WAV and optionally a peak-safe raw WAV."""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from collections import defaultdict, deque
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import mido
import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from scipy.signal import resample_poly

if __package__:
    from .check_env import resolve_soundfont
else:
    from check_env import resolve_soundfont


def check_paths(inputs, outputs):
    seen = list(inputs)
    for path in outputs:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Unsafe output path: {path}")
        for other in seen:
            if (path.resolve() == other.resolve()
                    or (sys.platform == "darwin" and
                        str(path.resolve()).casefold() == str(other.resolve()).casefold())
                    or (path.exists() and other.exists() and path.samefile(other))):
                raise ValueError(f"Path conflict: {path} and {other}")
        if path.exists() or path.suffix.lower() != ".wav":
            raise ValueError(f"Choose a new .wav output path: {path}")
        seen.append(path)


def fluidsynth_audio(midi, soundfont, rate, directory):
    executable = shutil.which("fluidsynth")
    if not executable:
        raise ValueError("fluidsynth executable not found")
    # Preserve peaks above full scale until both gains have been calculated.
    intermediate = Path(directory) / "source.wav"
    result = subprocess.run(
        [executable, "-ni", "-F", str(intermediate), "-T", "wav", "-O", "float",
         "-r", str(rate), str(soundfont.resolve()), str(midi.resolve())],
        capture_output=True, text=True, errors="replace",
    )
    log = result.stderr + result.stdout
    if result.returncode or "error:" in log.lower() or not intermediate.is_file():
        raise ValueError(f"FluidSynth render failed: {log.strip()}")
    info = sf.info(intermediate)
    if info.samplerate != rate or info.subtype != "FLOAT":
        raise ValueError("FluidSynth did not produce the requested float WAV")
    return sf.read(intermediate, always_2d=True)[0]


def sine_audio(path, rate):
    """Test only. Mido merges tracks and applies the tempo map in seconds."""
    midi = mido.MidiFile(path)
    active = defaultdict(deque)
    notes = []
    seconds = 0.0
    end = 0
    for msg in midi:
        seconds += msg.time
        end = round(seconds * rate)
        if msg.type not in ("note_on", "note_off"):
            continue
        queue = active[msg.channel, msg.note]
        if msg.type == "note_on" and msg.velocity:
            queue.append((end, msg.velocity))
        elif queue:
            start, velocity = queue.popleft()
            notes.append((start, end, msg.note, velocity))
    if any(active.values()):
        raise ValueError("Unterminated MIDI note")
    mono = np.zeros(end)
    for start, stop, pitch, velocity in notes:
        n = stop - start
        frequency = 440 * 2 ** ((pitch - 69) / 12)
        tone = np.sin(2 * np.pi * frequency * np.arange(n) / rate)
        fade = min(rate // 200, n // 2)
        if fade:
            ramp = np.linspace(0, 1, fade)
            tone[:fade] *= ramp
            tone[-fade:] *= ramp[::-1]
        mono[start:stop] += tone * (0.25 * velocity / 127)
    return np.column_stack((mono, mono))


def loudness(audio, rate):
    if not len(audio) or not np.isfinite(audio).all() or not np.any(audio):
        raise ValueError("Silent, empty or invalid audio")
    # Pad only the measurement buffer to one 400 ms gating block.
    missing = math.ceil(0.4 * rate) - len(audio)
    if missing > 0:
        audio = np.pad(audio, ((0, missing), (0, 0)))
    value = float(pyln.Meter(rate).integrated_loudness(audio))
    if not math.isfinite(value):
        raise ValueError("Audio below the integrated loudness gate")
    return value


def true_peak(audio):
    # Overlap beyond the FIR support to avoid artificial peaks at chunk edges.
    peak = 0.0
    for start in range(0, len(audio), 262144):
        stop = min(start + 262144, len(audio))
        left = max(0, start - 16)
        up = resample_poly(audio[left:stop + 16], 4, 1, axis=0)
        block = up[4 * (start - left):4 * (stop - left)]
        peak = max(peak, float(np.max(np.abs(block))))
    return 20 * math.log10(peak)


def write_version(path, audio, rate, source_lufs, source_peak, target, ceiling):
    desired = 0.0 if target is None else target - source_lufs
    safe = ceiling - source_peak - 0.01  # Allow for PCM24 quantization.
    gain = min(desired, safe)
    scaled = audio * 10 ** (gain / 20)
    if np.max(np.abs(scaled)) >= 1:
        raise ValueError("Unsafe PCM output level")
    sf.write(path, scaled, rate, subtype="PCM_24", format="WAV")
    del scaled
    stored, _ = sf.read(path, always_2d=True)
    actual = loudness(stored, rate)
    peak = true_peak(stored)
    if peak > ceiling:
        raise ValueError("Stored WAV exceeds true peak ceiling")
    return dict(target_lufs=target, actual_lufs=actual, true_peak_dbtp=peak,
                gain_db=gain, peak_limited=gain < desired)


def render(args):
    rate = args.sample_rate
    if not 8000 <= rate <= 96000:
        raise ValueError("Sample rate must be between 8000 and 96000 Hz")
    if not math.isfinite(args.target_lufs) or not math.isfinite(args.max_true_peak):
        raise ValueError("LUFS and peak settings must be finite")
    if args.max_true_peak > 0:
        raise ValueError("True peak ceiling must be <= 0 dBTP")
    if not args.midi.is_file():
        raise ValueError("MIDI file not found")
    inputs = [args.midi]
    versions = {"matched": (args.out, args.target_lufs)}
    if args.also_raw:
        versions["raw"] = (args.also_raw, None)
    if not args.test_synth:
        config = resolve_soundfont(args.soundfont)
        if not config["exists"]:
            raise ValueError("SoundFont missing: set --soundfont or MUSIC_STUDIO_SF2")
        soundfont = Path(config["path"])
        inputs.append(soundfont)
    check_paths(inputs, [path for path, _ in versions.values()])

    report = dict(status="OK", evidence="DSP Analysis", sample_rate=rate,
                  bit_depth=24, max_true_peak_dbtp=args.max_true_peak,
                  synth="test-synth" if args.test_synth else "fluidsynth")
    with ExitStack() as stack:
        staged = {}
        for name, (path, _) in versions.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            directory = stack.enter_context(TemporaryDirectory(dir=path.parent))
            staged[name] = Path(directory) / "output.wav"
        if args.test_synth:
            audio = sine_audio(args.midi, rate)
        else:
            audio = fluidsynth_audio(args.midi, soundfont, rate, staged["matched"].parent)
        source_lufs = loudness(audio, rate)
        source_peak = true_peak(audio)
        report.update(source_lufs=source_lufs, source_true_peak_dbtp=source_peak)
        for name, (path, target) in versions.items():
            report[name] = write_version(staged[name], audio, rate, source_lufs,
                                         source_peak, target, args.max_true_peak)
            report[name]["path"] = str(path)
        for name, (path, _) in versions.items():
            # Stage on the destination volume. A concurrent writer must never be replaced.
            path.hardlink_to(staged[name])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--midi", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--also-raw", type=Path)
    parser.add_argument("--soundfont")
    parser.add_argument("--target-lufs", type=float, default=-18.0)
    parser.add_argument("--max-true-peak", type=float, default=-1.0)
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--test-synth", action="store_true", help="Sine waves for tests only")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = render(args)
    except (OSError, ValueError, RuntimeError, EOFError, ArithmeticError) as exc:
        error = str(exc) or "Invalid or truncated MIDI"
        if args.json:
            print(json.dumps(dict(status="BLOCKED", error=error), ensure_ascii=False))
        else:
            print(f"BLOCKED: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    else:
        print(f"DSP Analysis | {report['synth']} | PCM24 / {args.sample_rate} Hz")
        for name in ("matched", "raw"):
            if name in report:
                item = report[name]
                print(f"{name} {item['path']} | target_lufs={item['target_lufs']} | "
                      f"{item['actual_lufs']:.2f} LUFS | {item['true_peak_dbtp']:.2f} dBTP | "
                      f"gain={item['gain_db']:+.2f} dB | peak_limited={item['peak_limited']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
