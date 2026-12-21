"""只用合成 MIDI 与仓内模板，通过 CLI 核对退出码和中文报告。"""

import copy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import mido
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/verify_lock.py"
TEMPLATE = ROOT / "templates/locks.yaml"
START, END = 8 * 4 * 480, 16 * 4 * 480


def note(channel, pitch, start, duration=120):
    return [
        mido.Message("note_on", channel=channel, note=pitch, velocity=80, time=start),
        mido.Message("note_off", channel=channel, note=pitch, velocity=64, time=duration),
    ]


def score():
    midi = mido.MidiFile(type=1, ticks_per_beat=480)
    midi.add_track("conductor").extend([
        mido.MetaMessage("time_signature", numerator=4, denominator=4),
        mido.MetaMessage("key_signature", key="C"),
        mido.MetaMessage("set_tempo", tempo=714286, time=120),
    ])
    midi.add_track("01_vocal_melody").extend(note(0, 64, 60))
    midi.add_track("02_piano").extend(note(1, 52, START))
    midi.add_track("03_bass").extend(note(2, 40, START))
    midi.add_track("04_drums").extend(note(9, 36, 0))
    return midi


class Case:
    def __init__(self, folder):
        self.base = score()
        self.candidate = copy.deepcopy(self.base)
        self.locks = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
        self.folder = folder

    def run(self, expected, *, raw=None):
        self.base.save(self.folder / "v1.mid")
        self.candidate.save(self.folder / "v2.mid")
        if raw is None:
            raw = yaml.safe_dump(self.locks, allow_unicode=True)
        if raw:
            (self.folder / "locks-v1.yaml").write_text(raw, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--base", "v1.mid", "--candidate", "v2.mid",
             "--locks", "locks-v1.yaml", "--report", "lock-diff-v2.md"],
            cwd=self.folder, capture_output=True, text=True,
        )
        report = self.folder / "lock-diff-v2.md"
        text = report.read_text(encoding="utf-8") if report.exists() else ""
        assert result.returncode == expected, result.stderr + text
        status = ("PASS", "FAIL", "BLOCKED")[expected]
        assert status in result.stdout and status in text.splitlines()[0]
        if expected != 2:
            assert "MIDI Analysis" in text and "差异明细" in text
        return text


@pytest.fixture
def case():
    with TemporaryDirectory(dir=ROOT) as folder:
        yield Case(Path(folder))


@pytest.mark.parametrize("delta", [-1, 1])
@pytest.mark.parametrize("index", [1, 2], ids=["onset", "duration"])
def test_one_tick(case, delta, index):
    case.candidate.tracks[1][index].time += delta
    report = case.run(1)
    assert "vocal_melody" in report and "删除" in report and "新增" in report
    assert "位置 60" in report and "时值 120" in report
    assert ("位置 " + str(60 + delta) if index == 1 else "时值 " + str(120 + delta)) in report


@pytest.mark.parametrize("first,second,code", [(5, 20, 0), (5, 21, 0), (6, 20, 1)])
def test_fifo_across_edit_boundary(case, first, second, code):
    # 先起的音跨过左边界，受保护。只有第二个音的关音时刻可变。
    for midi, off1, off2 in [(case.base, 5, 20), (case.candidate, first, second)]:
        a, b = note(2, 40, START - 10, off1)
        c, d = note(2, 40, 10, off2 - off1)
        midi.tracks[3][1:] = [a, c, b, d]
    report = case.run(code)
    if code:
        assert "时值 15" in report and "时值 16" in report


@pytest.mark.parametrize("side", ["base", "candidate"])
def test_zero_velocity_note_on_is_note_off(case, side):
    getattr(case, side).tracks[1][2] = mido.Message("note_on", note=64, velocity=0, time=120)
    case.run(0)


@pytest.mark.parametrize("change", ["none", "pitch", "delete", "drop_track"])
def test_rename_and_reorder_never_grant_edit_rights(case, change):
    tracks = case.candidate.tracks
    tracks[1].name, tracks[3].name = tracks[3].name, tracks[1].name
    tracks[1], tracks[3] = tracks[3], tracks[1]
    if change == "pitch":
        tracks[3][1].note = tracks[3][2].note = 65
    elif change == "delete":
        del tracks[3][1:]
    elif change == "drop_track":
        tracks.pop(3)
    report = case.run(0 if change == "none" else 1)
    assert "vocal_melody" in report


@pytest.mark.parametrize("side", ["base", "candidate"])
@pytest.mark.parametrize("extra", [0, 1])
def test_exact_cross_tpq(case, side, extra):
    midi = getattr(case, side)
    midi.ticks_per_beat = 960
    for track in midi.tracks:
        for msg in track:
            msg.time *= 2
    midi.tracks[1][1].time += extra
    report = case.run(extra)
    if extra:
        assert "121/960" in report and "1/8" in report


@pytest.mark.parametrize("index,kind", [(1, "time_signature"), (2, "key_signature"), (3, "tempo_map")])
def test_global_one_tick_even_on_editable_track(case, index, kind):
    track = case.candidate.tracks[0]
    event = track.pop(index)
    if index < len(track):
        track[index].time += event.time
    event.time += 1
    case.candidate.tracks[4].insert(1, event)
    assert kind in case.run(1)


def test_explicit_global_allow(case):
    case.locks["locked_global"].remove("tempo_map")
    case.locks["editable"]["global_allow"] = ["tempo_map"]
    case.candidate.tracks[0][3].tempo += 1
    case.run(0)


@pytest.mark.parametrize("name,start,code", [
    ("", None, 1), ("03_bass", None, 1), ("other", START, 1),
    ("06_strings", START - 1, 1), ("06_strings", START, 0), ("strings", END, 1),
])
def test_extra_track_including_silent(case, name, start, code):
    track = case.candidate.add_track(name)
    if start is not None:
        track.extend(note(5, 71, start))
    report = case.run(code)
    if code:
        assert "未授权新增轨道" in report


@pytest.mark.parametrize("start,duration,code", [
    (START, 120, 0), (START - 1, 1, 1), (END - 120, 120, 0),
    (END - 120, 121, 1), (END, 120, 1),
])
def test_half_open_section_and_crossing_note(case, start, duration, code):
    case.candidate.tracks[3][1:] = note(2, 41, start, duration)
    case.run(code)


def test_default_deny_unlisted_piano_in_editable_section(case):
    case.candidate.tracks[2][1].velocity += 1
    assert "piano" in case.run(1)


def test_join_adjacent_authorized_sections(case):
    case.locks["editable"]["sections"] = ["last_two_lines", "first_two_lines"]
    case.candidate.tracks[3][1:] = note(2, 41, START - 1, 2)
    case.run(0)


@pytest.mark.parametrize("delta,code", [(-1, 1), (0, 0)])
def test_section_uses_baseline_meter_changes(case, delta, code):
    for midi in (case.base, case.candidate):
        midi.tracks[0].append(mido.MetaMessage("time_signature", numerator=3, denominator=4,
                                               time=4 * 480 - 120))
    # 第一小节 4/4，此后 3/4，第九小节始于第 25 个四分音符拍之后。
    case.candidate.tracks[3][1:] = note(2, 41, 25 * 480 + delta)
    case.run(code)


def test_same_tick_controller_order(case):
    for midi, values in [(case.base, (0, 127)), (case.candidate, (127, 0))]:
        for value in values:
            midi.tracks[1].append(mido.Message("control_change", control=64, value=value))
    assert "事件顺序变化" in case.run(1)


def test_new_track_cannot_control_locked_channel(case):
    case.candidate.add_track("06_strings").append(
        mido.Message("pitchwheel", channel=0, pitch=100, time=START)
    )
    assert "未授权新增轨道" in case.run(1)


def test_global_inside_editable_window_still_locked(case):
    case.candidate.tracks[3].append(mido.MetaMessage("set_tempo", tempo=700000))
    assert "tempo_map" in case.run(1)


@pytest.mark.parametrize("level,code", [("notes_only", 0), ("expression", 1)])
@pytest.mark.parametrize("kind", ["velocity", "pitchwheel", "CC1", "CC11", "CC64"])
def test_expression_level(case, level, code, kind):
    case.locks["locked_tracks"][0]["check_level"] = level
    melody = case.candidate.tracks[1]
    if kind == "velocity":
        melody[1].velocity -= 1
    elif kind == "pitchwheel":
        melody.append(mido.Message(kind, pitch=1))
    else:
        melody.append(mido.Message("control_change", control=int(kind[2:]), value=1))
    report = case.run(code)
    if code:
        assert kind in report


@pytest.mark.parametrize("raw", ["", "{}", "[broken", "policy: default_deny\npolicy: allow"])
def test_missing_or_invalid_yaml(case, raw):
    assert "受阻原因" in case.run(2, raw=raw)


def test_duplicate_editable_key_is_not_silently_overwritten(case):
    raw = TEMPLATE.read_text(encoding="utf-8") + "\neditable: " + yaml.safe_dump(
        case.locks["editable"], default_flow_style=True
    )
    assert "重复键" in case.run(2, raw=raw)


def test_missing_cli_parameters(case):
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=case.folder,
                            capture_output=True, text=True)
    assert result.returncode == 2 and "BLOCKED" in result.stderr


def test_report_must_not_overwrite_input(case):
    path = case.folder / "v1.mid"
    case.base.save(path)
    before = path.read_bytes()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", "v1.mid", "--candidate", "v2.mid",
         "--locks", "locks-v1.yaml", "--report", "v1.mid"],
        cwd=case.folder, capture_output=True, text=True,
    )
    assert result.returncode == 2 and "BLOCKED" in result.stderr
    assert path.read_bytes() == before


@pytest.mark.parametrize("reason", ["global", "level", "role", "anchor", "section", "policy", "note"])
def test_incomplete_checks_block(case, reason):
    if reason == "global":
        case.locks["locked_global"].pop()
    elif reason == "level":
        case.locks["locked_tracks"][0]["check_level"] = "unknown"
    elif reason == "role":
        case.locks["locked_tracks"][0]["role"] = "pad"
    elif reason == "anchor":
        case.locks["sections"]["last_two_lines"]["tick_start"] = START + 1
    elif reason == "section":
        case.locks["editable"]["sections"] = ["undefined"]
    elif reason == "policy":
        case.locks["policy"] = "allow"
    elif reason == "note":
        case.candidate.tracks[1].pop()
    assert "必检项未完成" in case.run(2)


def test_unknown_editable_field(case):
    case.locks["editable"]["section_end"] = "9:1"
    case.run(2)


def test_existing_report_is_preserved(case):
    case.base.save(case.folder / "v1.mid")
    case.candidate.save(case.folder / "v2.mid")
    report = case.folder / "notes.md"
    report.write_text("manual notes")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", "v1.mid", "--candidate", "v2.mid",
         "--locks", str(TEMPLATE), "--report", str(report)],
        cwd=case.folder, capture_output=True, text=True, check=False,
    )
    assert report.read_text() == "manual notes"
    assert result.returncode == 2 and "BLOCKED" in result.stderr
