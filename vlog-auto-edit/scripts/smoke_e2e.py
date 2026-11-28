#!/usr/bin/env python3
"""端到端合成测试：构造模拟双机素材（含 HLG HDR、竖视频、120fps、3:4 竖照、模糊废片、BGM），
真实贯通 01_ingest -> 02_analyze -> 03_reframe_layout -> 04_narrate_sub -> 05_render_review
（同时验证 landscape_compat 与 pure_portrait 两种画布模式，以及 preview + final 双阶段交付）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import soundfile as sf

from common import SCRIPTS_DIR, VLOG_ROOT, load_json, run_cmd, run_ffprobe_json, save_json_atomic, tool_env, tool_path


def make_synthetic_dataset(raw_dir: Path, bgm_path: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    ff = tool_path("ffmpeg")

    # 1. 模拟 Pocket 4P 4K 风格横屏视频（带低音环境风声）
    run_cmd([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=25:duration=4",
        "-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.06:sample_rate=48000:duration=4",
        "-metadata", "creation_time=2026-11-28T06:00:00Z",
        "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-tag:v", "hvc1",
        "-c:a", "aac", "-ar", "48000",
        str(raw_dir / "DJI_0001_pocket_landscape.mp4"),
    ])

    # 2. 模拟小米 17 Pro Max 10-bit HLG (arib-std-b67) 横屏 HDR 视频
    run_cmd([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "mandelbrot=size=1280x720:rate=30:end_pts=100,trim=duration=3.5,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
        "-f", "lavfi", "-i", "sine=frequency=260:sample_rate=48000:duration=3.5",
        "-metadata", "creation_time=2026-11-28T06:05:00Z",
        "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "6M", "-tag:v", "hvc1",
        "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc",
        "-c:a", "aac", "-ar", "48000",
        str(raw_dir / "VID_xiaomi_hlg_hdr.mp4"),
    ])

    # 3. 模拟小米竖屏 9:16 视频（带较强声音峰值测试音频救援 + 暗房框排版）
    run_cmd([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30:duration=3.5",
        "-f", "lavfi", "-i", "sine=frequency=520:sample_rate=48000:duration=3.5",
        "-af", "volume=0.5",
        "-metadata", "creation_time=2026-11-28T06:10:00Z",
        "-c:v", "h264_videotoolbox", "-b:v", "4M",
        "-c:a", "aac", "-ar", "48000",
        str(raw_dir / "VID_xiaomi_portrait.mp4"),
    ])

    # 4. 模拟 120fps 高帧率视频（测试慢动作标记）
    run_cmd([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=120:duration=2.5",
        "-metadata", "creation_time=2026-11-28T06:15:00Z",
        "-c:v", "h264_videotoolbox", "-b:v", "5M",
        str(raw_dir / "DJI_0002_slowmo_120fps.mp4"),
    ])

    # 5. 模拟纯模糊废片视频（测试一级漏斗自动淘汰 + 淘汰联系表）
    run_cmd([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=#3a3a3a:s=1280x720:r=25:d=3",
        "-metadata", "creation_time=2026-11-28T06:20:00Z",
        "-c:v", "h264_videotoolbox", "-b:v", "1M",
        str(raw_dir / "DJI_0003_blur_reject.mp4"),
    ])

    # 6. 模拟小米 3:4 竖拍旅行照片 JPG（含高对比纹理避免判模糊）
    img = Image.new("RGB", (1200, 1600), (218, 206, 188))
    draw = ImageDraw.Draw(img)
    for y in range(0, 1600, 40):
        draw.line([(0, y), (1200, y)], fill=(180, 165, 145), width=2)
    draw.rectangle([220, 320, 980, 1280], fill=(72, 108, 126), outline=(245, 240, 232), width=10)
    draw.ellipse([440, 520, 760, 840], fill=(235, 185, 130))
    photo_path = raw_dir / "IMG_xiaomi_portrait.jpg"
    img.save(photo_path, format="JPEG", quality=92)
    run_cmd(
        [
            tool_path("exiftool"),
            "-overwrite_original",
            "-DateTimeOriginal=2026:11:28 14:12:00",
            "-Make=Xiaomi",
            "-Model=Xiaomi 17 Pro Max",
            "-FocalLengthIn35mmFormat=35",
            str(photo_path),
        ],
        check=False,
    )

    # 7. 合成 16 秒柔和三和弦测试 BGM WAV（含温和节拍感）
    sr = 48000
    t = np.linspace(0.0, 16.0, sr * 16, endpoint=False, dtype=np.float32)
    chord = (
        0.12 * np.sin(2 * np.pi * 261.63 * t)
        + 0.09 * np.sin(2 * np.pi * 329.63 * t)
        + 0.08 * np.sin(2 * np.pi * 392.00 * t)
    )
    pulse = 0.08 * np.exp(-((t % 0.6) * 14.0)) * np.sin(2 * np.pi * 110.0 * t)
    mono = (chord + pulse).astype(np.float32)
    stereo = np.stack([mono, mono], axis=1)
    bgm_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(bgm_path), stereo, sr)


def run_e2e() -> None:
    smoke_root = VLOG_ROOT / "projects/_smoke_e2e"
    if smoke_root.exists():
        shutil.rmtree(smoke_root)
    raw_dir = smoke_root / "_raw_synthetic"
    bgm_path = smoke_root / "_bgm_test.wav"
    make_synthetic_dataset(raw_dir, bgm_path)

    pipeline = str(SCRIPTS_DIR / "run_pipeline.py")

    def _run(args: list[str]) -> None:
        subprocess.run([sys.executable, pipeline, *args], env=tool_env(), check=True)

    # 1. prepare（入库 + 分析）
    _run([
        "prepare",
        "--input-dir", str(raw_dir),
        "--project", str(smoke_root),
        "--city", "镰仓",
        "--bgm", str(bgm_path),
        "--skip-whisper",
    ])

    manifest = load_json(smoke_root / "media_manifest.json")
    clips = manifest["machine"]["clips"]
    candidates = [c for c in clips.values() if c["funnel_status"] == "candidate"]
    rejected = [c for c in clips.values() if c["funnel_status"] == "rejected"]
    assert len(candidates) >= 4, f"候选数量不足: {len(candidates)}"
    assert len(rejected) >= 1, "模糊废片未被一级漏斗淘汰"
    assert (smoke_root / "rejected_contact_sheet.jpg").exists(), "缺少淘汰联系表"
    assert (smoke_root / "bgm_analysis.json").exists(), "缺少 BGM 分析"
    assert any(c["color_profile"] == "hlg" for c in clips.values()), "未识别 HLG HDR"
    assert any(c["is_slowmo_candidate"] for c in clips.values()), "未识别 120fps 慢动作"

    # 模拟 AI 看片后写入 semantic 分区 + edit_plan.json（含 2 句本地真实 TTS 中文旁白）
    for c in candidates:
        manifest["semantic"]["clips"][c["clip_id"]] = {
            "summary": f"模拟镜头 {c['clip_id']}",
            "role": "story",
            "score": 4.2,
        }
    save_json_atomic(smoke_root / "media_manifest.json", manifest)

    # 确认重跑 01_ingest 绝不覆盖已有 semantic 分区
    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "01_ingest.py"),
            "--input-dir", str(raw_dir),
            "--project", str(smoke_root),
            "--skip-proxies",
        ],
        env=tool_env(),
        check=True,
    )
    re_manifest = load_json(smoke_root / "media_manifest.json")
    assert len(re_manifest["semantic"]["clips"]) == len(candidates), "重跑入库意外覆盖了 semantic 分区！"

    # 构造覆盖横片、HLG、竖照画册、竖视频暗房框的 edit_plan.json
    ordered_cands = sorted(candidates, key=lambda x: x["capture_ts"])
    timeline = []
    for idx, c in enumerate(ordered_cands, 1):
        use_dur = min(2.6, c["duration_sec"]) if c["media_type"] == "video" else 2.5
        timeline.append({
            "order": idx,
            "clip_id": c["clip_id"],
            "use_in": c["src_in"],
            "use_out": round(c["src_in"] + use_dur, 3),
            "slowmo_factor": 1.5 if c["is_slowmo_candidate"] else 1.0,
            "role": "story",
        })
    edit_plan = {
        "schema_version": "2.1",
        "canvas_mode": "landscape_compat",
        "bgm_path": str(bgm_path),
        "timeline": timeline,
        "narration_blocks": [
            {
                "target_clip_ids": [timeline[0]["clip_id"], timeline[1]["clip_id"]],
                "lines": ["刚出车站就起风了", "海边的空气咸咸的"],
            }
        ],
    }
    save_json_atomic(smoke_root / "edit_plan.json", edit_plan)

    # 2. preview（720p 粗剪 + 真实本地 Qwen3-TTS 配音 + 霞鹜文楷 ASS 字幕 + 审核页）
    _run([
        "preview",
        "--project", str(smoke_root),
        "--tts-mode", "custom",
    ])
    prev_mp4 = smoke_root / "preview_720p.mp4"
    assert prev_mp4.exists() and prev_mp4.stat().st_size > 10000
    assert (smoke_root / "review.html").exists()
    ass_txt = (smoke_root / "build/preview/subtitles.ass").read_text(encoding="utf-8")
    assert "刚出车站就起风了" in ass_txt and "PlayResY: 1080" in ass_txt

    # 3. 额外检验储备能力 pure_portrait（纯竖屏 1080x1920 排版安全降级）
    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "03_reframe_layout.py"),
            "--project", str(smoke_root),
            "--stage", "preview",
            "--canvas-mode", "pure_portrait",
        ],
        env=tool_env(),
        check=True,
    )
    port_plan = load_json(smoke_root / "build/preview/layout_plan.json")
    assert port_plan["canvas_w"] == 540 and port_plan["canvas_h"] == 960

    # 4. final（4K landscape_compat 含真实 10-bit HLG->709 libplacebo + 三轨母带 + FCPXML v1.10）
    _run([
        "final",
        "--project", str(smoke_root),
        "--canvas-mode", "landscape_compat",
        "--tts-mode", "custom",
    ])
    final_mp4 = smoke_root / "output/final_landscape_compat.mp4"
    fcpxml = smoke_root / "output/timeline.fcpxml"
    assert final_mp4.exists() and final_mp4.stat().st_size > 20000
    assert fcpxml.exists()

    fprobe = run_ffprobe_json(final_mp4)
    vstream = next(s for s in fprobe["streams"] if s["codec_type"] == "video")
    astream = next(s for s in fprobe["streams"] if s["codec_type"] == "audio")
    assert int(vstream["width"]) == 3840 and int(vstream["height"]) == 2160
    assert int(astream["sample_rate"]) == 48000

    root = ET.fromstring(fcpxml.read_text(encoding="utf-8").split("\n", 2)[2])
    assert root.tag == "fcpxml" and root.attrib["version"] == "1.10"
    assert len(root.findall(".//adjust-conform[@type='none']")) >= len(timeline)

    print("\n================ E2E_ALL_CHECKS_PASSED ================")
    print(f"  preview_720p : {prev_mp4} ({prev_mp4.stat().st_size // 1024} KB)")
    print(f"  review.html  : {smoke_root / 'review.html'}")
    print(f"  final_4k     : {final_mp4} ({final_mp4.stat().st_size // 1024} KB, {vstream['width']}x{vstream['height']})")
    print(f"  fcpxml       : {fcpxml}")


if __name__ == "__main__":
    run_e2e()
