#!/usr/bin/env python3
"""Vlog 流水线一键总控入口：把 5 个脚本串联为 prepare / preview / final 三个确定性命令。"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from common import DEFAULT_STYLE_PATH, SCRIPTS_DIR, tool_env

SCRIPTS = SCRIPTS_DIR


def _run_step(script: str, args: list[str]) -> None:
    cmd = [sys.executable, str(SCRIPTS / script), *args]
    print(f"\n>>> 运行 {script} {' '.join(args)}")
    subprocess.run(cmd, env=tool_env(), check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Vlog 流水线总控：prepare / preview / final")
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="阶段 1+2：入库、时区校准、代理生成、稳态初筛与 BGM 分析")
    p_prep.add_argument("--input-dir", required=True)
    p_prep.add_argument("--project", required=True)
    p_prep.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
    p_prep.add_argument("--city", default="")
    p_prep.add_argument("--pocket-color", choices=["bt709", "dlog_m", "baked_nc"], default="bt709")
    p_prep.add_argument("--pocket-offset-sec", type=float, default=0.0)
    p_prep.add_argument("--bgm", default="")
    p_prep.add_argument("--skip-whisper", action="store_true")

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

    args = parser.parse_args()

    if args.command == "prepare":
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

        analyze_args = ["--project", args.project, "--style", args.style]
        if args.bgm:
            analyze_args += ["--bgm", args.bgm]
        if args.skip_whisper:
            analyze_args.append("--skip-whisper")
        _run_step("02_analyze.py", analyze_args)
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

    _run_step("05_render_review.py", ["--project", args.project, "--style", args.style, "--stage", stage])


if __name__ == "__main__":
    main()
