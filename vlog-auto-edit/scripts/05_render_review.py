#!/usr/bin/env python3
"""步骤 5：双阶段硬件渲染、Python 离线三轨母带混音、本地审核页与达芬奇 FCPXML 直写。

核心设计：
- 视频：按分流色彩链（BT.709 / HLG->libplacebo / D-Log M->lut3d）逐段硬编 + 无损 concat + libass 烧录。
- 音频：用 Python numpy/soundfile 离线预混三条等长 48kHz 立体声 WAV（旁白/同期声/BGM），
  精准实现 0.8s J-cut、0.6s L-cut 与确定性音量包络闪避，最后双遍 loudnorm 归一至 -15 LUFS。
- 交付：preview 阶段产出 720p MP4 + 零外部依赖 review.html；final 阶段产出 4K MP4 + timeline.fcpxml。
"""

from __future__ import annotations

import argparse
import html
import json
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from common import (
    DEFAULT_STYLE_PATH,
    FONTS_DIR,
    VLOG_ROOT,
    load_json,
    load_manifest,
    load_style,
    run_cmd,
    run_ffprobe_json,
    tool_path,
)


def db_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def build_video_filters(
    item: dict[str, Any],
    *,
    canvas_w: int,
    canvas_h: int,
    fps: int,
    color_cfg: dict[str, Any],
    stage: str,
) -> tuple[list[str], str]:
    """按素材色彩类型与排版模式构建单段 FFmpeg 视频滤镜链。"""
    pre_args: list[str] = []
    vf: list[str] = []
    layout = item["layout"]
    action = layout["action"]

    if action == "prerendered_png":
        return pre_args, f"fps={fps},format=yuv420p"

    # 1. 分流色彩映射（仅在 final 阶段处理原片 HDR / D-Log M；preview 代理已在 01_ingest 映射过）
    cprof = item["color_profile"]
    if stage == "final":
        if cprof in ("hlg", "pq"):
            pre_args = ["-init_hw_device", "vulkan=vk", "-filter_hw_device", "vk"]
            vf.append(
                "libplacebo=tonemapping=hable:colorspace=bt709:color_primaries=bt709:color_trc=bt709:format=yuv420p"
            )
        elif cprof == "dlog_m" and color_cfg.get("dlog_to_709_lut"):
            dlog_lut = Path(color_cfg["dlog_to_709_lut"]).expanduser()
            if dlog_lut.exists():
                vf.append(f"lut3d='{dlog_lut}'")

        style_lut = color_cfg.get("style_lut", "")
        skip_baked = bool(color_cfg.get("skip_style_lut_if_camera_baked", True))
        if style_lut and not (cprof == "baked_nc" and skip_baked):
            slut = Path(style_lut).expanduser()
            if slut.exists():
                vf.append(f"lut3d='{slut}'")

    # 2. 慢动作升格（仅对视频生效）
    slowmo = float(item.get("slowmo_factor", 1.0))
    if item["media_type"] == "video" and slowmo > 1.01:
        vf.append(f"setpts={slowmo:.4f}*PTS")

    # 3. 几何构图与横竖屏排版
    if action == "fill_scale":
        vf.append(
            f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={canvas_w}:{canvas_h}"
        )
    elif action == "static_crop":
        cp = layout["crop"]
        # preview 代理分辨率不同于原片，按比例换算 crop 坐标
        vf.append(
            f"crop=iw*{cp['w']}/{max(1, item.get('src_w_hint', cp['w']))}:"
            f"ih*{cp['h']}/{max(1, item.get('src_h_hint', cp['h']))}:"
            f"iw*{cp['x']}/{max(1, item.get('src_w_hint', cp['w']))}:"
            f"ih*{cp['y']}/{max(1, item.get('src_h_hint', cp['h']))}"
            if item.get("using_proxy")
            else f"crop={cp['w']}:{cp['h']}:{cp['x']}:{cp['y']}"
        )
        vf.append(f"scale={canvas_w}:{canvas_h}:flags=lanczos")
    elif action == "darkroom_frame":
        inner_h = int(round(canvas_h * float(layout.get("height_ratio", 0.86))))
        inner_h -= inner_h % 2
        bg = layout.get("bg_color", "#141413")
        border = int(layout.get("border_px", 2))
        vf.append(f"scale=-2:{inner_h}:flags=lanczos")
        if border > 0:
            vf.append(f"pad=iw+{border*2}:ih+{border*2}:{border}:{border}:color=#DCD7CC")
        vf.append(f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2:color={bg}")
    else:
        # letterbox_dark 安全降级居中留白框
        bg = layout.get("bg_color", "#0E0E0D")
        vf.append(
            f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2:color={bg}"
        )

    vf.append(f"fps={fps}")
    vf.append("format=yuv420p")
    return pre_args, ",".join(vf)


def render_video_segments(
    project_dir: Path,
    layout_plan: dict[str, Any],
    manifest: dict[str, Any],
    style: dict[str, Any],
    *,
    stage: str,
) -> Path:
    """逐段硬编为统一格式临时片，再无损 concat 为纯视频轨。"""
    seg_dir = project_dir / f"build/{stage}/segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    canvas_w, canvas_h = int(layout_plan["canvas_w"]), int(layout_plan["canvas_h"])
    fps = int(layout_plan["fps"])
    bitrate = "4500k" if stage == "preview" else "24000k"
    clips_map = manifest["machine"]["clips"]

    seg_paths: list[Path] = []
    for idx, item in enumerate(layout_plan["items"], 1):
        seg_out = seg_dir / f"seg_{idx:03d}_{item['clip_id']}.mp4"
        clip_meta = clips_map.get(item["clip_id"], {})
        item_ctx = dict(item)
        item_ctx["src_w_hint"] = clip_meta.get("width", canvas_w)
        item_ctx["src_h_hint"] = clip_meta.get("height", canvas_h)

        action = item["layout"]["action"]
        if action == "prerendered_png":
            src_input = Path(item["layout"]["png_path"])
            item_ctx["using_proxy"] = False
            pre_args, vf_str = build_video_filters(
                item_ctx, canvas_w=canvas_w, canvas_h=canvas_h, fps=fps, color_cfg=style["color"], stage=stage
            )
            cmd = [
                tool_path("ffmpeg"),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-loop",
                "1",
                "-t",
                f"{item['duration_sec']:.3f}",
                "-i",
                str(src_input),
                "-vf",
                vf_str,
                "-an",
                "-c:v",
                "hevc_videotoolbox",
                "-b:v",
                bitrate,
                "-tag:v",
                "hvc1",
                str(seg_out),
            ]
        else:
            use_proxy = stage == "preview" and item.get("review_proxy") and Path(item["review_proxy"]).exists()
            src_input = Path(item["review_proxy"]) if use_proxy else Path(item["src_path"])
            item_ctx["using_proxy"] = bool(use_proxy)
            pre_args, vf_str = build_video_filters(
                item_ctx, canvas_w=canvas_w, canvas_h=canvas_h, fps=fps, color_cfg=style["color"], stage=stage
            )
            in_args = (
                ["-loop", "1", "-t", f"{item['duration_sec']:.3f}", "-i", str(src_input)]
                if item["media_type"] == "photo"
                else ["-ss", f"{item['use_in']:.3f}", "-t", f"{(item['use_out'] - item['use_in']):.3f}", "-i", str(src_input)]
            )
            cmd = [
                tool_path("ffmpeg"),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *pre_args,
                *in_args,
                "-vf",
                vf_str,
                "-t",
                f"{item['duration_sec']:.3f}",
                "-an",
                "-c:v",
                "hevc_videotoolbox",
                "-b:v",
                bitrate,
                "-tag:v",
                "hvc1",
                str(seg_out),
            ]
        run_cmd(cmd)
        seg_paths.append(seg_out)

    concat_list = seg_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.resolve()}'" for p in seg_paths) + "\n", encoding="utf-8")
    joined_video = project_dir / f"build/{stage}/video_only.mp4"
    run_cmd(
        [
            tool_path("ffmpeg"),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            str(joined_video),
        ]
    )
    return joined_video


def _load_stereo_48k(src_media: Path, *, sr: int, start_sec: float | None = None, dur_sec: float | None = None, af: str = "") -> np.ndarray:
    """用 FFmpeg 解码并滤波为 48kHz 立体声 float32 numpy 数组。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        wav = Path(tmpdir) / "dec.wav"
        cmd = [tool_path("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
        if start_sec is not None:
            cmd += ["-ss", f"{max(0.0, start_sec):.3f}"]
        if dur_sec is not None:
            cmd += ["-t", f"{max(0.05, dur_sec):.3f}"]
        cmd += ["-i", str(src_media), "-vn", "-ac", "2", "-ar", str(sr)]
        if af:
            cmd += ["-af", af]
        cmd += ["-c:a", "pcm_f32le", str(wav)]
        proc = run_cmd(cmd, check=False)
        if proc.returncode != 0 or not wav.exists():
            return np.zeros((0, 2), dtype=np.float32)
        data, _ = sf.read(str(wav), dtype="float32", always_2d=True)
        return data


def _build_duck_envelope(total_samples: int, sr: int, voice_spans: list[tuple[float, float]], duck_db: float, ramp_sec: float) -> np.ndarray:
    """根据已知旁白区间生成确定性平滑增益包络（无侧链抽吸感）。"""
    env = np.ones(total_samples, dtype=np.float32)
    duck_gain = db_to_linear(duck_db)
    ramp_n = max(1, int(ramp_sec * sr))
    for s0, s1 in voice_spans:
        i0 = max(0, int(s0 * sr))
        i1 = min(total_samples, int(s1 * sr))
        env[i0:i1] = np.minimum(env[i0:i1], duck_gain)
        # 前坡柔降
        r0 = max(0, i0 - ramp_n)
        if i0 > r0:
            slope = np.linspace(1.0, duck_gain, i0 - r0, dtype=np.float32)
            env[r0:i0] = np.minimum(env[r0:i0], slope)
        # 后坡回升
        r1 = min(total_samples, i1 + ramp_n)
        if r1 > i1:
            slope = np.linspace(duck_gain, 1.0, r1 - i1, dtype=np.float32)
            env[i1:r1] = np.minimum(env[i1:r1], slope)
    return env[:, None]


def _probe_audio_duration(media_path: Path) -> float:
    """用 ffprobe 获取音频总时长（秒），失败时返回 0.0。"""
    try:
        info = run_ffprobe_json(media_path)
        return max(0.0, float(info.get("format", {}).get("duration", 0.0) or 0.0))
    except Exception:
        return 0.0


def _loop_with_crossfade(arr: np.ndarray, total_n: int, fade_n: int) -> np.ndarray:
    """当 BGM 短于成片时用交叉淡化拼接循环，避免硬接产生突兀断层。"""
    if len(arr) >= total_n:
        return arr[:total_n].copy()
    fade = min(max(0, fade_n), len(arr) // 4)
    if fade <= 1:
        reps = (total_n // len(arr)) + 1
        return np.tile(arr, (reps, 1))[:total_n]

    out = arr.copy()
    fade_out = np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
    fade_in = np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
    while len(out) < total_n:
        seam = out[-fade:] * fade_out + arr[:fade] * fade_in
        out = np.concatenate([out[:-fade], seam, arr[fade:]], axis=0)
    return out[:total_n]


def _normalize_master_wav(
    mixed: np.ndarray,
    raw_path: Path,
    norm_path: Path,
    *,
    sr: int,
    target_lufs: float,
) -> Path:
    """写原始混音并做静音保护与 loudnorm 响度归一。"""
    sf.write(str(raw_path), mixed, sr)
    if float(np.max(np.abs(mixed))) < 1e-5:
        norm_path.write_bytes(raw_path.read_bytes())
        return norm_path
    run_cmd(
        [
            tool_path("ffmpeg"),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_path),
            "-af",
            f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11",
            "-ar",
            str(sr),
            "-c:a",
            "pcm_s16le",
            str(norm_path),
        ]
    )
    return norm_path


def render_three_track_audio(
    project_dir: Path,
    layout_plan: dict[str, Any],
    narration_data: dict[str, Any] | None,
    style: dict[str, Any],
    *,
    stage: str,
    export_no_bgm: bool = False,
) -> dict[str, Path]:
    """用 Python 离线预混旁白/同期声/BGM 三条整轨 WAV，再用 FFmpeg 双遍 loudnorm 归一输出母带。"""
    aud_cfg = style["audio"]
    sr = int(aud_cfg.get("sample_rate", 48000))
    total_sec = float(layout_plan["total_duration_sec"])
    total_n = max(1, int(round(total_sec * sr)))

    out_dir = project_dir / f"build/{stage}/audio"
    out_dir.mkdir(parents=True, exist_ok=True)

    track_voice = np.zeros((total_n, 2), dtype=np.float32)
    track_ambient = np.zeros((total_n, 2), dtype=np.float32)
    track_bgm = np.zeros((total_n, 2), dtype=np.float32)

    voice_spans: list[tuple[float, float]] = []
    hp_hz = int(aud_cfg.get("voice_highpass_hz", 80))
    voice_gain = db_to_linear(float(aud_cfg.get("voice_gain_db", 0.0)))

    # 1. 旁白整轨
    for seg in (narration_data or {}).get("segments", []):
        wav = Path(seg["wav_path"])
        if not wav.exists():
            continue
        arr = _load_stereo_48k(wav, sr=sr, af=f"highpass=f={hp_hz}")
        if arr.size == 0:
            continue
        start_i = max(0, int(round(float(seg["start_sec"]) * sr)))
        end_i = min(total_n, start_i + len(arr))
        if end_i > start_i:
            track_voice[start_i:end_i] += arr[: end_i - start_i] * voice_gain
            voice_spans.append((float(seg["start_sec"]), float(seg["end_sec"])))

    # 2. 同期声整轨（afftdn 轻降噪 + 0.8s J-cut 提前进 + 0.6s L-cut 延后出）
    j_lead = float(aud_cfg.get("j_cut_lead_sec", 0.8))
    l_tail = float(aud_cfg.get("l_cut_tail_sec", 0.6))
    denoise = str(aud_cfg.get("denoise_filter", "afftdn"))
    amb_gain = db_to_linear(float(aud_cfg.get("ambient_base_db", -6.0)))

    for item in layout_plan["items"]:
        if item["media_type"] != "video" or not item.get("has_audio"):
            continue
        if float(item.get("slowmo_factor", 1.0)) > 1.2:
            continue  # 慢动作片段默认不叠原速拉长噪音
        use_j = min(j_lead, float(item.get("head_handle", 0.0)), float(item["timeline_start"]))
        use_l = min(l_tail, float(item.get("tail_handle", 0.0)), max(0.0, total_sec - float(item["timeline_end"])))
        src_start = float(item["use_in"]) - use_j
        src_dur = float(item["duration_sec"]) + use_j + use_l
        arr = _load_stereo_48k(Path(item["src_path"]), sr=sr, start_sec=src_start, dur_sec=src_dur, af=f"{denoise}=nf=-25")
        if arr.size == 0:
            continue

        # 施加 J/L-cut 平滑淡入淡出
        fade_in_n = min(len(arr) // 3, int(max(0.25, use_j) * sr))
        fade_out_n = min(len(arr) // 3, int(max(0.25, use_l) * sr))
        if fade_in_n > 1:
            arr[:fade_in_n] *= np.linspace(0.0, 1.0, fade_in_n, dtype=np.float32)[:, None]
        if fade_out_n > 1:
            arr[-fade_out_n:] *= np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32)[:, None]

        tl_start_i = max(0, int(round((float(item["timeline_start"]) - use_j) * sr)))
        tl_end_i = min(total_n, tl_start_i + len(arr))
        if tl_end_i > tl_start_i:
            track_ambient[tl_start_i:tl_end_i] += arr[: tl_end_i - tl_start_i] * amb_gain

    if voice_spans:
        amb_env = _build_duck_envelope(
            total_n, sr, voice_spans, float(aud_cfg.get("ambient_duck_db", -8.0)), float(aud_cfg.get("duck_ramp_sec", 0.4))
        )
        track_ambient *= amb_env

    # 3. BGM 整轨（支持 offset 截取、响度归一、交叉淡化循环、头部淡入、旁白闪避与尾部淡出）
    bgm_path_str = str(layout_plan.get("bgm_path", "") or "").strip()
    bgm_offset_sec = max(0.0, float(layout_plan.get("bgm_offset_sec", 0.0) or 0.0))
    if bgm_path_str and not Path(bgm_path_str).exists():
        print(f"警告：layout_plan 中的 BGM 文件不存在，本次将以无 BGM 混音 -> {bgm_path_str}")
    elif bgm_path_str:
        bgm_file = Path(bgm_path_str)
        src_dur = _probe_audio_duration(bgm_file)
        if src_dur > 0.0 and bgm_offset_sec >= max(0.0, src_dur - 0.5):
            print(
                f"警告：bgm_offset_sec={bgm_offset_sec:.2f}s 超出音频时长 {src_dur:.2f}s，已回退从 0.0s 起播"
            )
            bgm_offset_sec = 0.0

        # 先把不同流派的 BGM 归一到统一基准（默认 -14 LUFS），再叠加风格卡的 bgm_base_db / bgm_duck_db
        bgm_norm_lufs = float(aud_cfg.get("bgm_norm_lufs", -14.0))
        norm_af = f"loudnorm=I={bgm_norm_lufs:.1f}:TP=-1.5:LRA=11"
        bgm_arr = _load_stereo_48k(
            bgm_file,
            sr=sr,
            start_sec=bgm_offset_sec if bgm_offset_sec > 0.0 else None,
            dur_sec=total_sec + 2.0,
            af=norm_af,
        )
        if bgm_arr.size == 0:
            # 极短或极端信号下 loudnorm 可能失败，降级为无滤波解码避免静默丢轨
            bgm_arr = _load_stereo_48k(
                bgm_file,
                sr=sr,
                start_sec=bgm_offset_sec if bgm_offset_sec > 0.0 else None,
                dur_sec=total_sec + 2.0,
            )

        if bgm_arr.size > 0:
            bgm_gain = db_to_linear(float(aud_cfg.get("bgm_base_db", -10.0)))
            if len(bgm_arr) < total_n:
                avail_sec = len(bgm_arr) / sr
                print(
                    f"提示：BGM 可用段（{avail_sec:.1f}s）短于成片（{total_sec:.1f}s），"
                    "已在循环接缝启用 1.5s 交叉淡化"
                )
            looped = _loop_with_crossfade(bgm_arr, total_n, int(1.5 * sr)) * bgm_gain
            if voice_spans:
                bgm_env = _build_duck_envelope(
                    total_n,
                    sr,
                    voice_spans,
                    float(aud_cfg.get("bgm_duck_db", -7.0)),
                    float(aud_cfg.get("duck_ramp_sec", 0.4)),
                )
                looped *= bgm_env
            fade_head = min(total_n // 6, int(float(aud_cfg.get("bgm_fade_in_sec", 0.4)) * sr))
            if fade_head > 1:
                looped[:fade_head] *= np.linspace(0.0, 1.0, fade_head, dtype=np.float32)[:, None]
            fade_tail = min(total_n // 3, int(2.5 * sr))
            if fade_tail > 1:
                looped[-fade_tail:] *= np.linspace(1.0, 0.0, fade_tail, dtype=np.float32)[:, None]
            track_bgm = looped

    p_voice = out_dir / "track_voice.wav"
    p_amb = out_dir / "track_ambient.wav"
    p_bgm = out_dir / "track_bgm.wav"
    p_raw_mix = out_dir / "master_raw.wav"
    p_master = out_dir / "master_norm.wav"

    sf.write(str(p_voice), np.clip(track_voice, -0.98, 0.98), sr)
    sf.write(str(p_amb), np.clip(track_ambient, -0.98, 0.98), sr)
    sf.write(str(p_bgm), np.clip(track_bgm, -0.98, 0.98), sr)

    target_lufs = float(aud_cfg.get("master_lufs", -15.0))
    mixed = np.tanh(track_voice + track_ambient + track_bgm)
    _normalize_master_wav(mixed, p_raw_mix, p_master, sr=sr, target_lufs=target_lufs)

    result = {"voice": p_voice, "ambient": p_amb, "bgm": p_bgm, "master": p_master}
    if export_no_bgm:
        p_raw_no_bgm = out_dir / "master_no_bgm_raw.wav"
        p_master_no_bgm = out_dir / "master_no_bgm_norm.wav"
        mixed_no_bgm = np.tanh(track_voice + track_ambient)
        _normalize_master_wav(mixed_no_bgm, p_raw_no_bgm, p_master_no_bgm, sr=sr, target_lufs=target_lufs)
        result["master_no_bgm"] = p_master_no_bgm
    return result


def mux_final_mp4(
    video_only: Path,
    master_wav: Path,
    ass_path: Path | None,
    out_mp4: Path,
    *,
    stage: str,
) -> Path:
    """将纯视频轨、母带音频与 ASS 字幕（通过 fontsdir 显式加载霞鹜文楷）封装输出。"""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    has_dialogue = ass_path and ass_path.exists() and "Dialogue:" in ass_path.read_text(encoding="utf-8")

    if has_dialogue:
        esc_ass = str(ass_path.resolve()).replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")
        fonts_opt = ""
        if FONTS_DIR.is_dir():
            esc_fonts = str(FONTS_DIR.resolve()).replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")
            fonts_opt = f":fontsdir='{esc_fonts}'"
        bitrate = "4500k" if stage == "preview" else "24000k"
        cmd = [
            tool_path("ffmpeg"),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_only),
            "-i",
            str(master_wav),
            "-vf",
            f"ass='{esc_ass}'{fonts_opt}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "hevc_videotoolbox",
            "-b:v",
            bitrate,
            "-tag:v",
            "hvc1",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            str(out_mp4),
        ]
    else:
        cmd = [
            tool_path("ffmpeg"),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_only),
            "-i",
            str(master_wav),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            str(out_mp4),
        ]
    run_cmd(cmd)
    return out_mp4


def generate_review_html(
    project_dir: Path,
    preview_mp4: Path,
    layout_plan: dict[str, Any],
    manifest: dict[str, Any],
    narration_data: dict[str, Any] | None,
) -> Path:
    """生成零外部依赖的本地交互审片页：点卡片跳时间点、勾选删留、一键导出修改意见 JSON。"""
    out_html = project_dir / "review.html"
    clips_map = manifest["machine"]["clips"]
    rel_vid = preview_mp4.relative_to(project_dir)
    rej_sheet = project_dir / "rejected_contact_sheet.jpg"

    cards_html: list[str] = []
    for it in layout_plan["items"]:
        cid = it["clip_id"]
        cmeta = clips_map.get(cid, {})
        thumb = Path(cmeta.get("thumb_path", ""))
        thumb_src = str(thumb.relative_to(project_dir)) if thumb.exists() and project_dir in thumb.parents else ""
        t0, t1 = it["timeline_start"], it["timeline_end"]
        action = it["layout"]["action"]
        fb = it["layout"].get("fallback_reason", "")
        cards_html.append(
            f"""
            <div class="card" data-clip="{html.escape(cid)}">
              <div class="thumb-wrap" onclick="seekTo({t0})">
                {"<img src='" + html.escape(thumb_src) + "'/>" if thumb_src else "<div class='no-img'>无缩略图</div>"}
                <span class="badge">#{it['order']} · {t0:.1f}s-{t1:.1f}s</span>
              </div>
              <div class="meta">
                <div><b>{html.escape(cid)}</b> ({html.escape(it['media_type'])})</div>
                <div class="sub">排版: {html.escape(action)} {html.escape(fb)}</div>
                <label><input type="checkbox" class="keep-cb" checked/> 保留此镜头</label>
                <input type="text" class="note-in" placeholder="修改意见（如：加长2秒 / 太晃换掉）"/>
              </div>
            </div>"""
        )

    nar_lines = "".join(
        f"<li onclick='seekTo({s['start_sec']})'>[{s['start_sec']:.1f}s-{s['end_sec']:.1f}s] {html.escape(s['text'])}</li>"
        for s in (narration_data or {}).get("segments", [])
    )

    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>Vlog 粗剪审片台 - {html.escape(project_dir.name)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#141413; color:#eaecef; margin:0; padding:24px; }}
  .top {{ display:grid; grid-template-columns: 1.6fr 1fr; gap:20px; align-items:start; }}
  video {{ width:100%; border-radius:10px; background:#000; max-height:62vh; }}
  .panel {{ background:#1e1e1c; padding:16px; border-radius:10px; }}
  .grid {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap:14px; margin-top:20px; }}
  .card {{ background:#1e1e1c; border-radius:10px; overflow:hidden; border:1px solid #2e2e2a; }}
  .thumb-wrap {{ position:relative; cursor:pointer; background:#000; height:140px; display:flex; align-items:center; justify-content:center; }}
  .thumb-wrap img {{ width:100%; height:100%; object-fit:cover; }}
  .badge {{ position:absolute; left:8px; bottom:8px; background:rgba(0,0,0,.72); padding:2px 8px; border-radius:4px; font-size:12px; }}
  .meta {{ padding:10px; font-size:13px; display:flex; flex-direction:column; gap:6px; }}
  .sub {{ color:#9d9b93; font-size:12px; }}
  .note-in {{ background:#121210; border:1px solid #333; color:#eee; padding:5px 8px; border-radius:6px; }}
  button {{ background:#dcd7cc; color:#141413; border:none; padding:10px 16px; border-radius:8px; font-weight:600; cursor:pointer; }}
  ul {{ padding-left:18px; max-height:240px; overflow:auto; }}
  li {{ cursor:pointer; margin:6px 0; font-size:13px; }}
  li:hover {{ text-decoration:underline; }}
  .rej img {{ max-width:100%; border-radius:8px; margin-top:10px; }}
</style>
</head>
<body>
  <h2>Vlog 粗剪审片台：{html.escape(project_dir.name)}（{layout_plan['canvas_mode']} · {layout_plan['total_duration_sec']}s）</h2>
  <div class="top">
    <video id="player" controls src="{html.escape(str(rel_vid))}"></video>
    <div class="panel">
      <h3>旁白时间轴（点击跳转）</h3>
      <ul>{nar_lines or "<li>当前版本未配旁白</li>"}</ul>
      <div style="margin-top:12px;">
        <textarea id="globalNote" rows="3" style="width:100%;background:#121210;color:#eee;border:1px solid #333;border-radius:6px;padding:8px;" placeholder="整体修改建议（如：节奏再慢一点、把第3段挪到开头）"></textarea>
      </div>
      <div style="margin-top:10px;">
        <button onclick="exportFeedback()">导出修改意见 review_feedback.json</button>
      </div>
    </div>
  </div>
  <h3 style="margin-top:24px;">镜头时间线（点击缩略图跳转播放）</h3>
  <div class="grid">{''.join(cards_html)}</div>
  {"<div class='rej'><h3>已淘汰片段联系表（如需捞回请记下 clip_id）</h3><img src='rejected_contact_sheet.jpg'/></div>" if rej_sheet.exists() else ""}
<script>
  const player = document.getElementById('player');
  function seekTo(sec) {{ player.currentTime = sec; player.play(); }}
  function exportFeedback() {{
    const clips = [...document.querySelectorAll('.card')].map(el => ({{
      clip_id: el.dataset.clip,
      keep: el.querySelector('.keep-cb').checked,
      note: el.querySelector('.note-in').value.trim()
    }}));
    const payload = {{ global_note: document.getElementById('globalNote').value.trim(), clips }};
    const blob = new Blob([JSON.stringify(payload, null, 2)], {{type: 'application/json'}});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'review_feedback.json';
    a.click();
  }}
</script>
</body>
</html>
"""
    out_html.write_text(page, encoding="utf-8")
    return out_html


def write_fcpxml_v110(
    project_dir: Path,
    layout_plan: dict[str, Any],
    audio_tracks: dict[str, Path],
) -> Path:
    """用 Python 标准库 ElementTree 直写 FCPXML v1.10（显式 spatialConform=none + 三轨离线母带）。"""
    fps = int(layout_plan["fps"])
    canvas_w, canvas_h = int(layout_plan["canvas_w"]), int(layout_plan["canvas_h"])
    total_frames = max(1, int(round(float(layout_plan["total_duration_sec"]) * fps)))

    def _ft(sec: float) -> str:
        return f"{max(0, int(round(sec * fps)))}/{fps}s"

    fcpxml = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(fcpxml, "resources")
    ET.SubElement(
        resources,
        "format",
        id="r1",
        name=f"FFVideoFormat{canvas_h}p{fps}",
        frameDuration=f"1/{fps}s",
        width=str(canvas_w),
        height=str(canvas_h),
    )

    asset_ids: dict[str, str] = {}
    rid_num = 2

    def _add_asset(file_path: Path, dur_sec: float, has_video: bool, has_audio: bool) -> str:
        nonlocal rid_num
        key = str(file_path.resolve())
        if key in asset_ids:
            return asset_ids[key]
        rid = f"r{rid_num}"
        rid_num += 1
        asset_el = ET.SubElement(
            resources,
            "asset",
            id=rid,
            name=file_path.name,
            start="0s",
            duration=_ft(dur_sec),
            hasVideo="1" if has_video else "0",
            hasAudio="1" if has_audio else "0",
            audioSources="1" if has_audio else "0",
            audioChannels="2" if has_audio else "0",
            audioRate="48000" if has_audio else "0",
        )
        ET.SubElement(asset_el, "media-rep", kind="original-media", src=file_path.resolve().as_uri())
        asset_ids[key] = rid
        return rid

    lib = ET.SubElement(fcpxml, "library")
    ev = ET.SubElement(lib, "event", name=project_dir.name)
    proj = ET.SubElement(ev, "project", name=f"{project_dir.name}_{layout_plan['canvas_mode']}")
    seq = ET.SubElement(
        proj,
        "sequence",
        format="r1",
        duration=f"{total_frames}/{fps}s",
        tcStart="0s",
        tcFormat="NDF",
        audioLayout="stereo",
        audioRate="48k",
    )
    spine = ET.SubElement(seq, "spine")

    first_clip_el: ET.Element | None = None
    for it in layout_plan["items"]:
        is_png = it["layout"]["action"] == "prerendered_png"
        src_p = Path(it["layout"]["png_path"]) if is_png else Path(it["src_path"])
        rid = _add_asset(src_p, max(it["duration_sec"], it["use_out"]), has_video=True, has_audio=False)
        clip_el = ET.SubElement(
            spine,
            "asset-clip",
            ref=rid,
            name=it["clip_id"],
            offset=_ft(it["timeline_start"]),
            start="0s" if is_png or it["media_type"] == "photo" else _ft(it["use_in"]),
            duration=_ft(it["duration_sec"]),
            enabled="1",
        )
        # 显式设 spatialConform=none，防止达芬奇自动错误缩放横竖混排素材
        ET.SubElement(clip_el, "adjust-conform", type="none")
        if first_clip_el is None:
            first_clip_el = clip_el

    # 挂载三条等长 48kHz 离线音频母带到主时间线起点（lane -1/-2/-3）
    if first_clip_el is not None:
        for lane, (role_name, wav_path) in enumerate(
            [("dialogue", audio_tracks["voice"]), ("effects", audio_tracks["ambient"]), ("music", audio_tracks["bgm"])],
            start=1,
        ):
            if not wav_path.exists():
                continue
            rid = _add_asset(wav_path, float(layout_plan["total_duration_sec"]), has_video=False, has_audio=True)
            ET.SubElement(
                first_clip_el,
                "asset-clip",
                ref=rid,
                lane=str(-lane),
                name=f"track_{role_name}",
                offset="0s",
                start="0s",
                duration=f"{total_frames}/{fps}s",
                audioRole=role_name,
            )

    out_xml = project_dir / "output/timeline.fcpxml"
    out_xml.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(fcpxml, space="  ")
    xml_body = ET.tostring(fcpxml, encoding="unicode")
    out_xml.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + xml_body + "\n", encoding="utf-8")
    return out_xml


def run_render(
    project_dir: Path,
    *,
    style_path: Path,
    stage: str,
    export_no_bgm: bool = False,
) -> None:
    style = load_style(style_path)
    manifest = load_manifest(project_dir)
    layout_plan = load_json(project_dir / f"build/{stage}/layout_plan.json")
    if not layout_plan:
        raise SystemExit(f"缺少 build/{stage}/layout_plan.json，请先运行 03_reframe_layout.py")

    narration_data = load_json(project_dir / f"build/{stage}/narration_timeline.json")
    ass_path = Path(narration_data["ass_path"]) if narration_data and narration_data.get("ass_path") else None

    print(f"[1/4] 硬件加速渲染视频段 [{stage} | {layout_plan['canvas_w']}x{layout_plan['canvas_h']}]...")
    video_only = render_video_segments(project_dir, layout_plan, manifest, style, stage=stage)

    want_no_bgm = export_no_bgm and stage == "final"
    print("[2/4] Python 离线预混三轨 48kHz 母带（旁白 / 同期声 J-L cut / BGM 包络）...")
    audio_tracks = render_three_track_audio(
        project_dir,
        layout_plan,
        narration_data,
        style,
        stage=stage,
        export_no_bgm=want_no_bgm,
    )

    out_mp4 = project_dir / ("preview_720p.mp4" if stage == "preview" else f"output/final_{layout_plan['canvas_mode']}.mp4")
    print(f"[3/4] 封装成片与 ASS 字幕 -> {out_mp4.name} ...")
    mux_final_mp4(video_only, audio_tracks["master"], ass_path, out_mp4, stage=stage)

    if want_no_bgm and "master_no_bgm" in audio_tracks:
        no_bgm_mp4 = project_dir / f"output/final_{layout_plan['canvas_mode']}_no_bgm.mp4"
        print(f"[3b/4] 额外封装无 BGM 成片母带 -> {no_bgm_mp4.name} ...")
        mux_final_mp4(video_only, audio_tracks["master_no_bgm"], ass_path, no_bgm_mp4, stage=stage)

    if stage == "preview":
        html_path = generate_review_html(project_dir, out_mp4, layout_plan, manifest, narration_data)
        print(f"[4/4] 审核页就绪 -> {html_path}")
    else:
        xml_path = write_fcpxml_v110(project_dir, layout_plan, audio_tracks)
        print(f"[4/4] 达芬奇逃生舱就绪 -> {xml_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="步骤 5：双阶段硬件渲染、三轨混音、审核页与 FCPXML 导出")
    parser.add_argument("--project", required=True)
    parser.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
    parser.add_argument("--stage", choices=["preview", "final"], default="preview")
    parser.add_argument(
        "--export-no-bgm",
        action="store_true",
        help="final 阶段额外导出不含 BGM 的成片母带（保留旁白与同期声）",
    )
    args = parser.parse_args()

    run_render(
        Path(args.project).expanduser(),
        style_path=Path(args.style).expanduser(),
        stage=args.stage,
        export_no_bgm=args.export_no_bgm,
    )


if __name__ == "__main__":
    main()
