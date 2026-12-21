#!/usr/bin/env python3
"""Vlog 流水线一键总控入口：把 5 个脚本串联为 prepare / analyze-bgm / preview / final 确定性命令。"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from common import DEFAULT_STYLE_PATH, SCRIPTS_DIR, load_yaml, save_yaml, tool_env

SCRIPTS = SCRIPTS_DIR


def _run_step(script: str, args: list[str]) -> None:
    cmd = [sys.executable, str(SCRIPTS / script), *args]
    print(f"\n>>> 运行 {script} {' '.join(args)}")
    subprocess.run(cmd, env=tool_env(), check=True)


def _persist_trip_bgm(project_dir: Path, bgm_path: str) -> None:
    """将项目当前绑定的 BGM 路径持久化到 trip.yaml（传空串表示清除绑定）。"""
    trip_path = project_dir / "trip.yaml"
    trip_cfg = load_yaml(trip_path) if trip_path.exists() else {"trip_name": project_dir.name}
    if bgm_path:
        trip_cfg["bgm_path"] = str(Path(bgm_path).expanduser().resolve())
    else:
        trip_cfg.pop("bgm_path", None)
    save_yaml(trip_path, trip_cfg)


def main() -> None:
    parser = argparse.ArgumentParser(description="Vlog 流水线总控：prepare / analyze-bgm / preview / final")
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="阶段 1+2：入库、时区校准、代理生成、稳态初筛与可选 BGM 分析")
    p_prep.add_argument("--input-dir", required=True)
    p_prep.add_argument("--project", required=True)
    p_prep.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
    p_prep.add_argument("--city", default="")
    p_prep.add_argument("--pocket-color", choices=["bt709", "dlog_m", "baked_nc"], default="bt709")
    p_prep.add_argument("--pocket-offset-sec", type=float, default=0.0)
    p_prep.add_argument("--bgm", default="")
    p_prep.add_argument("--skip-whisper", action="store_true")

    p_bgm = sub.add_parser("analyze-bgm", help="独立绑定并秒级分析 BGM 节拍与情绪段落（或 --clear 清除 BGM）")
    p_bgm.add_argument("--project", required=True)
    source = p_bgm.add_mutually_exclusive_group(required=True)
    source.add_argument("--bgm", default="", help="本地 BGM 音频路径（.mp3/.wav/.m4a/.aac/.flac）")
    source.add_argument("--clear", action="store_true", help="清除项目绑定的 BGM 并删除旧 bgm_analysis.json")

    for name, help_txt in [
        ("preview", "阶段 3+4+5：生成 720p 粗剪视频 + 本地交互审片页 review.html"),
        ("final", "阶段 3+4+5：渲染最终 4K/1080p 成片 + 三轨母带 + 达芬奇 timeline.fcpxml"),
    ]:
        p = sub.add_parser(name, help=help_txt)
        p.add_argument("--project", required=True)
        p.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
        p.add_argument("--canvas-mode", choices=["", "landscape_compat", "pure_landscape", "pure_portrait"], default="")
        p.add_argument("--tts-mode", choices=["", "custom", "design", "qwen3-clone", "indextts15"], default="")
        p.add_argument("--ref-audio", default="")
        p.add_argument("--ref-text", default="")
        p.add_argument("--check-cer", action="store_true")
        p.add_argument("--auto-draft", action="store_true")
        if name == "final":
            p.add_argument(
                "--export-no-bgm",
                action="store_true",
                help="额外导出不含 BGM 的成片母带（保留旁白与同期声），便于在平台叠加正版曲库",
            )

    args = parser.parse_args()

    if args.command == "prepare":
        resolved_bgm = ""
        if args.bgm:
            bgm_file = Path(args.bgm).expanduser()
            if not bgm_file.is_file():
                raise SystemExit(f"指定的 BGM 文件不存在: {bgm_file}")
            resolved_bgm = str(bgm_file.resolve())

        ingest_args = [
            "--input-dir", args.input_dir,
            "--project", args.project,
            "--style", args.style,
            "--pocket-color", args.pocket_color,
            "--pocket-offset-sec", str(args.pocket_offset_sec),
        ]
        if args.city:
            ingest_args += ["--city", args.city]
        _run_step("01_ingest.py", ingest_args)

        if resolved_bgm:
            _persist_trip_bgm(Path(args.project).expanduser(), resolved_bgm)

        analyze_args = ["--project", args.project, "--style", args.style]
        if resolved_bgm:
            analyze_args += ["--bgm", resolved_bgm]
        if args.skip_whisper:
            analyze_args.append("--skip-whisper")
        _run_step("02_analyze.py", analyze_args)
        return

    if args.command == "analyze-bgm":
        project_dir = Path(args.project).expanduser()
        if args.clear:
            _persist_trip_bgm(project_dir, "")
            _run_step("02_analyze.py", ["--project", args.project, "--bgm-only"])
            return
        if not args.bgm:
            raise SystemExit("analyze-bgm 需提供 --bgm <音频路径> 或 --clear")
        bgm_file = Path(args.bgm).expanduser()
        if not bgm_file.is_file():
            raise SystemExit(f"指定的 BGM 文件不存在: {bgm_file}")
        resolved_bgm = str(bgm_file.resolve())
        _run_step("02_analyze.py", ["--project", args.project, "--bgm", resolved_bgm, "--bgm-only"])
        _persist_trip_bgm(project_dir, resolved_bgm)
        return

    stage = args.command
    layout_args = ["--project", args.project, "--style", args.style, "--stage", stage]
    if args.canvas_mode:
        layout_args += ["--canvas-mode", args.canvas_mode]
    if args.auto_draft:
        layout_args.append("--auto-draft")
    _run_step("03_reframe_layout.py", layout_args)

    nar_args = ["--project", args.project, "--style", args.style, "--stage", stage]
    if args.tts_mode:
        nar_args += ["--tts-mode", args.tts_mode]
    if args.ref_audio:
        nar_args += ["--ref-audio", args.ref_audio]
    if args.ref_text:
        nar_args += ["--ref-text", args.ref_text]
    if args.check_cer:
        nar_args.append("--check-cer")
    _run_step("04_narrate_sub.py", nar_args)

    render_args = ["--project", args.project, "--style", args.style, "--stage", stage]
    if stage == "final" and getattr(args, "export_no_bgm", False):
        render_args.append("--export-no-bgm")
    _run_step("05_render_review.py", render_args)


if __name__ == "__main__":
    main()
