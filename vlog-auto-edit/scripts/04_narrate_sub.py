#!/usr/bin/env python3
"""步骤 4：文案合规检查、分句本地克隆配音与采样级零错字 ASS 字幕生成。

核心设计（零 MFA / FunASR 外部依赖）：
1. 按单条字幕（<=16 字）逐句调用 voice_tool.synthesize_block() 独立合成 WAV 并裁净首尾静音。
2. 各句 WAV 的真实采样长度直接决定起止毫秒，显示文本直取原稿，实现 0 错字与毫秒级同步。
3. 结合对应镜头的 Vision bottom_15_occupied 标记，自动抬高字幕避让人脸。
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from common import (
    DEFAULT_STYLE_PATH,
    VLOG_ROOT,
    load_json,
    load_style,
    load_yaml,
    save_json_atomic,
)
from voice_tool import count_zh_chars, synthesize_block


def format_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    hours, rem = divmod(cs, 360000)
    mins, rem = divmod(rem, 6000)
    secs, centis = divmod(rem, 100)
    return f"{hours}:{mins:02d}:{secs:02d}.{centis:02d}"


def clean_subtitle_line(line: str, strip_trailing_punct: bool) -> str:
    txt = line.strip()
    if strip_trailing_punct:
        txt = txt.rstrip("，。！？、；,.!?")
    return txt


def validate_narration_text(lines: list[str], banned: list[str], max_chars: int) -> list[str]:
    warnings: list[str] = []
    for line in lines:
        for word in banned:
            if word in line:
                warnings.append(f"命中禁词「{word}」: {line}")
        n = count_zh_chars(line)
        if n > max_chars:
            warnings.append(f"单句偏长({n}>{max_chars}字): {line}")
    return warnings


def write_ass_subtitles(
    events: list[dict[str, Any]],
    out_ass: Path,
    *,
    sub_cfg: dict[str, Any],
    is_portrait: bool,
) -> Path:
    """生成固定 PlayResY=1080 的日系极简 ASS 字幕（由 libass 自动按目标分辨率缩放）。"""
    play_res_y = int(sub_cfg.get("play_res_y", 1080))
    play_res_x = 608 if is_portrait else 1920
    if is_portrait:
        # 竖屏 9:16 基准 1080x1920
        play_res_x, play_res_y = 1080, 1920

    font_zh = sub_cfg.get("font_zh", "LXGW WenKai")
    size_zh = int(sub_cfg.get("size_zh", 38))
    primary = sub_cfg.get("primary_color", "&H00EAECEF")
    outline_c = sub_cfg.get("outline_color", "&H64141413")
    back_c = sub_cfg.get("back_color", "&H80000000")
    outline = float(sub_cfg.get("outline", 0.8))
    shadow = float(sub_cfg.get("shadow", 1.2))
    spacing = float(sub_cfg.get("letter_spacing", 1.8))
    margin_v = int(sub_cfg.get("margin_v", 72))
    margin_v_avoid = int(sub_cfg.get("margin_v_avoid_face", 165))
    if is_portrait:
        margin_v = int(margin_v * 2.2)
        margin_v_avoid = int(margin_v_avoid * 2.2)

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_zh},{size_zh},{primary},{primary},{outline_c},{back_c},"
        f"0,0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,60,60,{margin_v},1",
        f"Style: AvoidFace,{font_zh},{size_zh},{primary},{primary},{outline_c},{back_c},"
        f"0,0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,60,60,{margin_v_avoid},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    body: list[str] = []
    for ev in events:
        style_name = "AvoidFace" if ev.get("avoid_face") else "Default"
        s_tc = format_ass_time(ev["start_sec"])
        e_tc = format_ass_time(ev["end_sec"])
        text = ev["display_text"].replace("\n", r"\N")
        body.append(f"Dialogue: 0,{s_tc},{e_tc},{style_name},,0,0,0,,{text}")

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text("\n".join(header + body) + "\n", encoding="utf-8")
    return out_ass


def run_narrate_sub(
    project_dir: Path,
    *,
    style_path: Path,
    stage: str,
    tts_mode_override: str,
    ref_audio_override: Path | None,
    ref_text_override: str,
    check_cer: bool,
) -> dict[str, Any]:
    style = load_style(style_path)
    nar_cfg = style["narration"]
    sub_cfg = style["subtitles"]
    trip_cfg = load_yaml(project_dir / "trip.yaml")
    edit_plan = load_json(project_dir / "edit_plan.json")
    layout_plan = load_json(project_dir / f"build/{stage}/layout_plan.json")

    if not edit_plan or not layout_plan:
        raise SystemExit("缺少 edit_plan.json 或 layout_plan.json，请先运行 03_reframe_layout.py")

    items_by_id = {it["clip_id"]: it for it in layout_plan["items"]}
    total_dur = float(layout_plan["total_duration_sec"])
    is_portrait = layout_plan["canvas_mode"] == "pure_portrait"

    tts_mode = tts_mode_override or trip_cfg.get("tts_mode") or nar_cfg.get("tts_mode", "custom")
    ref_audio = ref_audio_override or (Path(trip_cfg["ref_audio"]) if trip_cfg.get("ref_audio") else None)
    ref_text = ref_text_override or str(trip_cfg.get("ref_text", ""))
    # 若未提供参考干声且默认模式是克隆，自动回退 custom 并给出清晰提示
    if tts_mode in ("qwen3-clone", "indextts15") and ref_audio is None:
        print("提示：未配置本人参考干声 ref_audio，自动回退为 custom 预设音色。")
        tts_mode = "custom"

    nar_dir = project_dir / f"build/{stage}/narration"
    cache_dir = VLOG_ROOT / "assets/tts_cache"
    lead_in = float(nar_cfg.get("lead_in_sec", 0.4))
    block_pause = float(nar_cfg.get("block_pause_sec", 0.2))
    tail_breath = float(nar_cfg.get("tail_breath_sec", 0.8))
    min_sub_dur = float(sub_cfg.get("min_duration_sec", 1.0))

    segments_out: list[dict[str, Any]] = []
    ass_events: list[dict[str, Any]] = []
    all_warnings: list[str] = []
    total_voice_sec = 0.0

    for b_idx, block in enumerate(edit_plan.get("narration_blocks", []), 1):
        lines = [s.strip() for s in block.get("lines", []) if s.strip()]
        if not lines:
            continue
        all_warnings.extend(
            validate_narration_text(lines, list(nar_cfg.get("banned_phrases", [])), int(sub_cfg["max_chars_per_line"]))
        )

        # 确定该旁白块绑定的画面时间槽位
        target_ids = block.get("target_clip_ids") or ([block["clip_id"]] if block.get("clip_id") else [])
        matched = [items_by_id[cid] for cid in target_ids if cid in items_by_id]
        if matched:
            slot_start = min(m["timeline_start"] for m in matched)
            slot_end = max(m["timeline_end"] for m in matched)
            avoid_face = any(m.get("bottom_15_occupied", False) for m in matched)
        else:
            slot_start = float(block.get("start_sec", 0.0))
            slot_end = float(block.get("end_sec", total_dur))
            avoid_face = False

        slot_budget = max(0.5, (slot_end - slot_start) - lead_in - tail_breath)
        total_chars = sum(max(1, count_zh_chars(ln)) for ln in lines)
        cursor = slot_start + lead_in

        for l_idx, line in enumerate(lines, 1):
            line_chars = max(1, count_zh_chars(line))
            est_target = max(1.0, (slot_budget - block_pause * (len(lines) - 1)) * (line_chars / total_chars))
            wav_path = nar_dir / f"b{b_idx:02d}_l{l_idx:02d}.wav"
            res = synthesize_block(
                text=line,
                out_path=wav_path,
                mode=tts_mode,
                ref_audio=ref_audio,
                ref_text=ref_text,
                target_sec=est_target,
                seed=42 + b_idx * 13 + l_idx,
                cache_dir=cache_dir,
                check_cer=check_cer,
                cer_threshold=float(nar_cfg.get("cer_retry_threshold", 0.08)),
                max_retries=int(nar_cfg.get("max_retries", 2)),
            )

            seg_start = round(cursor, 3)
            seg_end = round(cursor + res.duration_sec, 3)
            overflow = round(seg_end - (slot_end - 0.15), 3)
            if overflow > 0.0:
                all_warnings.append(
                    f"旁白块 b{b_idx:02d}_l{l_idx:02d} 超出槽位 {overflow:.2f}s（建议借用镜头余量或缩写）：{line}"
                )

            display_text = clean_subtitle_line(line, bool(sub_cfg.get("strip_trailing_punct", True)))
            segments_out.append(
                {
                    "id": f"b{b_idx:02d}_l{l_idx:02d}",
                    "text": line,
                    "display_text": display_text,
                    "wav_path": str(res.wav_path),
                    "start_sec": seg_start,
                    "end_sec": seg_end,
                    "duration_sec": round(res.duration_sec, 3),
                    "atempo_applied": round(res.atempo_applied, 3),
                    "cer": res.cer,
                    "avoid_face": avoid_face,
                    "overflow_sec": max(0.0, overflow),
                }
            )
            ass_events.append(
                {
                    "start_sec": seg_start,
                    "end_sec": max(seg_end, round(seg_start + min_sub_dur, 3)),
                    "display_text": display_text,
                    "avoid_face": avoid_face,
                }
            )
            total_voice_sec += res.duration_sec
            cursor = seg_end + block_pause

    # 补充纯画面标题字卡（若 edit_plan 指定了 title_cards，不走 TTS，仅进 ASS）
    for card in edit_plan.get("title_cards", []):
        ass_events.append(
            {
                "start_sec": float(card["start_sec"]),
                "end_sec": float(card["end_sec"]),
                "display_text": clean_subtitle_line(str(card["text"]), False),
                "avoid_face": bool(card.get("avoid_face", False)),
            }
        )

    ass_events.sort(key=lambda e: e["start_sec"])
    ass_path = project_dir / f"build/{stage}/subtitles.ass"
    write_ass_subtitles(ass_events, ass_path, sub_cfg=sub_cfg, is_portrait=is_portrait)

    voice_ratio = round(total_voice_sec / max(total_dur, 1e-3), 3)
    if voice_ratio > float(nar_cfg.get("max_voice_ratio", 0.45)):
        all_warnings.append(f"旁白时长占比 {voice_ratio:.0%} 超过上限 {nar_cfg['max_voice_ratio']:.0%}，建议删减留白。")

    timeline_data = {
        "schema_version": "2.1",
        "stage": stage,
        "tts_mode": tts_mode,
        "total_voice_sec": round(total_voice_sec, 3),
        "voice_ratio": voice_ratio,
        "ass_path": str(ass_path),
        "warnings": all_warnings,
        "segments": segments_out,
    }
    save_json_atomic(project_dir / f"build/{stage}/narration_timeline.json", timeline_data)
    print(
        f"配音字幕完成 [{stage}]：{len(segments_out)} 句旁白（占比 {voice_ratio:.0%}）"
        f"| 告警 {len(all_warnings)} 条 -> {ass_path.name}"
    )
    for w in all_warnings:
        print(f"  [WARN] {w}")
    return timeline_data


def main() -> None:
    parser = argparse.ArgumentParser(description="步骤 4：分句克隆配音与零错字 ASS 字幕生成")
    parser.add_argument("--project", required=True)
    parser.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
    parser.add_argument("--stage", choices=["preview", "final"], default="preview")
    parser.add_argument("--tts-mode", choices=["", "custom", "design", "qwen3-clone", "indextts15"], default="")
    parser.add_argument("--ref-audio", default="")
    parser.add_argument("--ref-text", default="")
    parser.add_argument("--check-cer", action="store_true", help="开启 mlx-whisper 字错率质检重抽")
    args = parser.parse_args()

    run_narrate_sub(
        Path(args.project).expanduser(),
        style_path=Path(args.style).expanduser(),
        stage=args.stage,
        tts_mode_override=args.tts_mode,
        ref_audio_override=Path(args.ref_audio).expanduser() if args.ref_audio else None,
        ref_text_override=args.ref_text,
        check_cer=args.check_cer,
    )


if __name__ == "__main__":
    main()
