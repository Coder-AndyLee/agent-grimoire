#!/usr/bin/env python3
"""按 locks.yaml v1 校验 MIDI。退出码 0 通过，1 有差异，2 未能完成校验。"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

import mido
import yaml


ROLES = {"vocal_melody", "piano", "bass", "drums", "guitar", "strings",
         "pad", "counter_melody", "other"}
GLOBAL = {"set_tempo": "tempo_map", "time_signature": "time_signature",
          "key_signature": "key_signature"}
EXPRESSION = {"pitchwheel", "CC1", "CC11", "CC64"}
Time = int | Fraction


class Blocked(ValueError):
    """输入不完整或无法无损核验。"""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


class LockLoader(yaml.SafeLoader):
    """禁止 YAML 重复键静默覆盖锁定策略。"""

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        require(len(result) == len(node.value), "契约含重复键")
        return result


class Event(NamedTuple):
    at: Time
    kind: str
    detail: str
    duration: Time | None = None
    velocity: int | None = None

    def describe(self):
        text = f"位置 {self.at} · {self.kind} {self.detail}"
        if self.duration is not None:
            text += f" 时值 {self.duration}"
        if self.velocity is not None:
            text += f" velocity={self.velocity}"
        return text


@dataclass
class Track:
    index: int
    name: str
    channels: set[int]
    events: list[Event]
    role: str = "未声明"

    @property
    def label(self):
        return f"轨 {self.index} {self.name or '（无名）'}"


def read_tracks(midi, normalize):
    """逐轨累加 delta tick。保留起音处的位置，以免按结束顺序重排音符。"""
    tracks, globals_ = [], []
    for index, raw in enumerate(midi.tracks):
        track = Track(index, raw.name, set(), [])
        tracks.append(track)
        pending = defaultdict(deque)
        tick = 0
        for msg in raw:
            tick += msg.time
            if msg.type in {"track_name", "end_of_track"}:
                continue
            at = normalize(tick)
            if hasattr(msg, "channel"):
                track.channels.add(msg.channel)
            if msg.type in {"note_on", "note_off"}:
                queue = pending[msg.channel, msg.note]
                detail = f"channel={msg.channel} pitch={msg.note}"
                if msg.type == "note_on" and msg.velocity:
                    queue.append(len(track.events))
                    track.events.append(Event(at, "音符", detail, velocity=msg.velocity))
                else:
                    require(queue, f"{track.label} 多余的关音 {detail} @ {tick} tick")
                    i = queue.popleft()
                    note = track.events[i]
                    track.events[i] = note._replace(duration=at - note.at)
                continue

            kind = GLOBAL.get(msg.type, msg.type)
            if kind == "control_change":
                kind = f"CC{msg.control}"
            detail = " ".join(f"{k}={v!r}" for k, v in msg.dict().items()
                              if k not in {"type", "time"})
            target = globals_ if msg.type in GLOBAL else track.events
            target.append(Event(at, kind, detail))
        require(not any(pending.values()), f"{track.label} 存在未配对的起音")
    globals_.sort(key=lambda e: (e.at, e.kind))
    return tracks, globals_


def meter_map(midi):
    changes = {}
    for track in midi.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "time_signature":
                changes[tick] = (msg.numerator, msg.denominator)
    return sorted(changes.items())


def bar_tick(position, tpq, meters):
    """以基线拍号图定位 1-based 小节:拍。MIDI 未设拍号时默认为 4/4。"""
    require(isinstance(position, str) and re.fullmatch(r"[1-9]\d*:[1-9]\d*", position),
            f"小节:拍坐标非法 {position!r}")
    bar, beat = map(int, position.split(":"))
    origin, first, numerator, denominator = 0, 1, 4, 4
    whole = 4 * tpq
    for tick, meter in meters:
        bars, remainder = divmod((tick - origin) * denominator, numerator * whole)
        if first + bars > bar:
            break
        require(not remainder and meter[0] > 0, "拍号变化不在小节边界，无法定位段落")
        origin, first = tick, first + bars
        numerator, denominator = meter
    require(beat <= numerator, f"拍号范围外的坐标 {position}")
    offset, remainder = divmod(((bar - first) * numerator + beat - 1) * whole, denominator)
    require(not remainder, f"段落坐标 {position} 无法精确落在整数 tick")
    return origin + offset


def section_ticks(section, tpq, meters):
    require(isinstance(section, dict), "段落必须是映射")
    bounds = []
    for side in ("start", "end"):
        anchors = [section[k] for k in (f"tick_{side}", f"{side}_tick") if k in section]
        if f"bar_{side}" in section:
            anchors.append(bar_tick(section[f"bar_{side}"], tpq, meters))
        require(anchors and all(type(t) is int and t >= 0 and t == anchors[0] for t in anchors),
                f"段落 {side} 坐标缺失、非法或与 tick 锚点不符")
        bounds.append(anchors[0])
    require(bounds[0] < bounds[1], "段落终点必须晚于起点")
    return bounds


def names(mapping, key, allowed):
    values = mapping.get(key)
    require(isinstance(values, list) and all(isinstance(v, str) and v in allowed for v in values)
            and len(set(values)) == len(values), f"{key} 缺失、重复或含非法值")
    return set(values)


@dataclass
class Policy:
    levels: dict[str, str]
    editable: set[str]
    new_roles: set[str]
    global_allow: set[str]
    windows: list[tuple[Time, Time]]

    def inside(self, event):
        # 跨界音符整音保护。恰在右端点结束允许，恰在右端点起音不允许。
        return any(lo <= event.at < hi and event.at + (event.duration or 0) <= hi
                   for lo, hi in self.windows)

    def protected(self, track, role):
        result = []
        for event in track.events:
            if role in self.editable and self.inside(event):
                continue
            if self.levels.get(role) == "notes_only":
                if event.kind in EXPRESSION:
                    continue
                event = event._replace(velocity=None)
            result.append(event)
        return result


def load_policy(path, midi, tracks, normalize):
    doc = yaml.load(path.read_text(encoding="utf-8"), Loader=LockLoader)
    require(isinstance(doc, dict) and type(doc.get("schema_version")) is int
            and doc["schema_version"] == 1 and doc.get("policy") == "default_deny",
            "需提供 schema_version 1 和 default_deny 契约")
    edit = doc.get("editable")
    require(isinstance(edit, dict), "缺少 editable 白名单")
    require(set(edit) <= {"tracks", "sections", "allow_new_tracks_with_roles", "global_allow"},
            "editable 包含未知字段，请核对白名单")
    editable = names(edit, "tracks", ROLES)
    new_roles = names(edit, "allow_new_tracks_with_roles", editable)
    global_types = set(GLOBAL.values())
    global_allow = names(edit, "global_allow", global_types)
    require(names(doc, "locked_global", global_types) == global_types - global_allow,
            "全局必检项缺失或与 global_allow 冲突")

    sections = doc.get("sections")
    require(isinstance(sections, dict), "缺少 sections 段落定义")
    selected = names(edit, "sections", sections)
    require(not editable or selected, "可编辑轨道缺少授权段落")
    meters = meter_map(midi)
    ranges = []
    for name, section in sections.items():
        start, end = section_ticks(section, midi.ticks_per_beat, meters)
        if name in selected:
            ranges.append((normalize(start), normalize(end)))
    # 相邻或重叠的授权区间取并集，连接点两侧均获授权时允许连音。
    windows = []
    for start, end in sorted(ranges):
        if windows and start <= windows[-1][1]:
            start, previous_end = windows.pop()
            end = max(previous_end, end)
        windows.append((start, end))

    roles = doc.get("track_roles")
    require(isinstance(roles, list) and roles, "缺少 track_roles 基线映射")
    for item in roles:
        require(isinstance(item, dict) and item.get("role") in ROLES, "非法轨道角色")
        index = item.get("track_index")
        channel = item.get("channel")
        require(type(index) is int and 0 <= index < len(tracks), f"基线轨道索引非法 {index}")
        track = tracks[index]
        require(track.role == "未声明" and item.get("track_name") == track.name
                and type(channel) is int and 0 <= channel < 16 and track.channels <= {channel},
                f"{track.label} 基线映射重复或名称、通道不符")
        track.role = item["role"]
        track.channels.add(channel)  # 静默基线轨也保留契约通道

    locked = doc.get("locked_tracks")
    require(isinstance(locked, list), "缺少 locked_tracks")
    levels = {}
    for item in locked:
        require(isinstance(item, dict), "非法 locked_tracks 条目")
        role, level = item.get("role"), item.get("check_level")
        require(role in ROLES and role not in levels and role not in editable
                and level in {"notes_only", "expression"}, f"锁定角色或 check_level 非法、冲突 {role}")
        require(any(t.role == role and any(e.duration is not None for e in t.events)
                    for t in tracks), f"必检角色 {role} 缺少基线音符")
        levels[role] = level
    require(editable <= {t.role for t in tracks} | new_roles, "可编辑角色缺少基线映射或新增授权")
    return Policy(levels, editable, new_roles, global_allow, windows)


def differences(label, before, after):
    if before == after:
        return []
    lines = []
    old, new = Counter(before), Counter(after)
    for action, changes in (("删除", old - new), ("新增", new - old)):
        for event, count in changes.items():
            lines.append(f"{label} · {action} ×{count} · {event.describe()}")
    if not lines:
        # 同时刻的控制器、程序、起音等消息仍有先后语义。
        i = next(i for i, e in enumerate(before) if e != after[i])
        lines.append(f"{label} · 事件顺序变化 · {before[i].describe()} → {after[i].describe()}")
    return lines


def compare_tracks(base, candidate, policy):
    """按基线角色投影两侧事件，一对一匹配。轨名和顺序只辅助定位差异。"""
    expected = [policy.protected(t, t.role) for t in base]
    protected_channels = set().union(*(t.channels for t in base if t.role not in policy.editable))

    def allowed_new(track):
        # 新轨没有基线索引，仅接受模板命名（如 06_strings）或精确角色名。
        role = re.sub(r"^\d+_", "", track.name)
        return (role in policy.new_roles and not track.channels & protected_channels
                and all(policy.inside(e) for e in track.events))

    # 对重复内容或静默轨，优先消耗不能单独作为合法新增轨的候选。
    optional = {t.index for t in candidate if allowed_new(t)}
    choices = []
    for old in base:
        matches = [t.index for t in candidate
                   if t.channels <= old.channels
                   and policy.protected(t, old.role) == expected[old.index]]
        matches.sort(key=lambda j: (j in optional, candidate[j].name != old.name))
        choices.append(matches)

    owner = {}

    def match(i, seen):
        for j in choices[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or match(owner[j], seen):
                owner[j] = i
                return True
        return False

    missing = [t for t in base if not match(t.index, set())]
    remaining = {t.index for t in candidate} - owner.keys()
    issues = []
    for old in missing:
        label = f"{old.label}（{old.role}）"
        if not remaining:
            issues.append(f"{label} · 轨道缺失")
            continue
        # 无法精确匹配已构成失败。选最接近的轨道，仅用于显示差异。
        j = min(remaining, key=lambda k: (candidate[k].name != old.name,
                                         candidate[k].channels != old.channels,
                                         k != old.index, k))
        remaining.remove(j)
        new = candidate[j]
        label += f" → {new.label}"
        if not new.channels <= old.channels:
            issues.append(f"{label} · 未授权通道 {sorted(new.channels - old.channels)}")
        issues.extend(differences(label, expected[old.index], policy.protected(new, old.role)))
    for j in sorted(remaining - optional):
        issues.append(f"未授权新增轨道 · {candidate[j].label}（角色、通道或段落未获授权）")
    return issues


def verify(base, candidate, locks):
    old, new = mido.MidiFile(base), mido.MidiFile(candidate)
    for midi in (old, new):
        require(midi.type in (0, 1) and midi.tracks and midi.ticks_per_beat > 0,
                "需要有同步轨道且 TPQ 为正的 Format 0/1 MIDI")
    a, b = old.ticks_per_beat, new.ticks_per_beat
    if a == b:
        base_time = candidate_time = int
        unit = "tick"
    else:
        def base_time(tick):
            return Fraction(tick, a)

        def candidate_time(tick):
            return Fraction(tick, b)

        unit = "四分音符拍（精确分数）"

    before, globals_before = read_tracks(old, base_time)
    after, globals_after = read_tracks(new, candidate_time)
    policy = load_policy(locks, old, before, base_time)
    issues = differences("全局", [e for e in globals_before if e.kind not in policy.global_allow],
                         [e for e in globals_after if e.kind not in policy.global_allow])
    issues.extend(compare_tracks(before, after, policy))
    checks = "、".join(sorted(set(GLOBAL.values()) - policy.global_allow)) or "均已授权"
    levels = "、".join(f"{role} ({level})" for role, level in policy.levels.items())
    summary = [
        f"基线 {base.name} → 候选 {candidate.name}，契约 {locks.name}",
        f"TPQ {a} → {b}，位置与时值单位为 {unit}，从 0 开始",
        f"默认拒绝 · 轨道数 {len(before)} → {len(after)} · 全段锁定 {levels or '按默认规则'}",
        f"全局检查 · {checks}",
    ]
    return summary, issues


class LockParser(argparse.ArgumentParser):
    def error(self, message):
        super().error(f"BLOCKED · 参数错误 · {message}")


def main(argv=None):
    parser = LockParser(description=__doc__, allow_abbrev=False)
    for name in ("base", "candidate", "locks", "report"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args(argv)
    report = args.report
    try:
        for path in (args.base, args.candidate, args.locks):
            require(report.resolve() != path.resolve()
                    and not (report.exists() and path.exists() and report.samefile(path)),
                    "报告不得覆盖输入文件")
        try:
            summary, issues = verify(args.base, args.candidate, args.locks)
            code = 1 if issues else 0
        except Exception as exc:
            # CLI 边界：解析器或检查器异常均表示未完成，不能与已确认的差异共用退出码 1。
            code = 2
            summary = ["必检项未完成"]
            if isinstance(exc, OSError):
                reason = exc.strerror or str(exc)
                if exc.filename:
                    reason += f" · {Path(exc.filename).name}"
            elif isinstance(exc, Blocked):
                reason = str(exc)
            else:
                reason = f"{type(exc).__name__} · {exc}"
            issues = [f"无法核验 · {reason}"]

        status = ("PASS", "FAIL", "BLOCKED")[code]
        lines = [f"# MIDI 锁定校验 · {status}", "",
                 "依据 · " + ("MIDI Analysis" if code != 2 else "检查未完成"), ""]
        lines.extend(f"- {line}" for line in summary)
        lines.extend(["", "## 差异明细" if code != 2 else "## 受阻原因", ""])
        lines.extend(f"- {line}" for line in issues or ["受保护事件零差异"])
        report.parent.mkdir(parents=True, exist_ok=True)
        with report.open("x", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
    except (OSError, Blocked) as exc:
        print(f"BLOCKED · {exc}", file=sys.stderr)
        return 2
    print(f"{status} · {report.name}")
    return code


if __name__ == "__main__":
    sys.exit(main())
