#!/usr/bin/env python3
"""步骤 2：稳态切段、三级看片漏斗初筛（含音频救援）、Apple Vision 主体检测与 BGM 分析。

固化产出：
- 更新 media_manifest.json 的 machine.clips 分区（含 src_in/out、head/tail_handle、Vision 框、音频救援标）；
- candidate_batches.json：按每批 <=18 段 / <=90s 切好的多模态看片清单（超量标记拆 flash 子代理）；
- rejected_contact_sheet.jpg：所有淘汰片带 clip_id 与淘汰理由的缩略图拼图，方便随时人工捞回；
- bgm_analysis.json：BGM BPM、鼓点时间点与能量情绪段落（intro/verse/chorus/outro）。
"""

from __future__ import annotations

import argparse
import math
import tempfile
from pathlib import Path
from typing import Any

import cv2
import librosa
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scenedetect import ContentDetector, detect

from common import (
    DEFAULT_FONT_FILE,
    DEFAULT_STYLE_PATH,
    decode_audio_to_wav,
    load_manifest,
    load_style,
    load_yaml,
    run_cmd,
    save_json_atomic,
    save_manifest_machine_only,
    tool_path,
)


def analyze_image_vision(image_path: Path) -> dict[str, Any]:
    """调用 macOS 原生 Apple Vision（Apple Silicon ANE）检测人脸、人体、显著性主体框与底部 15% 安全区。"""
    import Quartz
    import Vision

    url = Quartz.CFURLCreateFromFileSystemRepresentation(
        None, str(image_path).encode("utf-8"), len(str(image_path).encode("utf-8")), False
    )
    img_src = Quartz.CGImageSourceCreateWithURL(url, None)
    if img_src is None:
        return {"faces": [], "subject_bbox": [0.25, 0.25, 0.5, 0.5], "bottom_15_occupied": False}
    cg_img = Quartz.CGImageSourceCreateImageAtIndex(img_src, 0, None)
    if cg_img is None:
        return {"faces": [], "subject_bbox": [0.25, 0.25, 0.5, 0.5], "bottom_15_occupied": False}

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_img, None)
    face_req = Vision.VNDetectFaceRectanglesRequest.alloc().init()
    human_req = Vision.VNDetectHumanRectanglesRequest.alloc().init()
    sal_req = Vision.VNGenerateAttentionBasedSaliencyImageRequest.alloc().init()
    handler.performRequests_error_([face_req, human_req, sal_req], None)

    def _to_tl_box(bb: Any) -> list[float]:
        # Vision 坐标系原点在左下角，转换为左上角归一化 [x, y, w, h]
        return [
            round(float(bb.origin.x), 4),
            round(1.0 - float(bb.origin.y) - float(bb.size.height), 4),
            round(float(bb.size.width), 4),
            round(float(bb.size.height), 4),
        ]

    faces = [_to_tl_box(obs.boundingBox()) for obs in (face_req.results() or [])]
    humans = [_to_tl_box(obs.boundingBox()) for obs in (human_req.results() or [])]
    sal_boxes: list[list[float]] = []
    for obs in sal_req.results() or []:
        for obj in obs.salientObjects() or []:
            sal_boxes.append(_to_tl_box(obj.boundingBox()))

    union_src = faces or humans or sal_boxes
    if union_src:
        x0 = min(b[0] for b in union_src)
        y0 = min(b[1] for b in union_src)
        x1 = max(b[0] + b[2] for b in union_src)
        y1 = max(b[1] + b[3] for b in union_src)
        subject_bbox = [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]
    else:
        subject_bbox = [0.2, 0.2, 0.6, 0.6]

    bottom_occupied = any((b[1] + b[3]) >= 0.85 for b in faces)
    face_span = 0.0
    if len(faces) >= 2:
        centers = [b[0] + b[2] / 2.0 for b in faces]
        face_span = round(max(centers) - min(centers), 4)

    return {
        "faces": faces,
        "face_count": len(faces),
        "multi_face_span": face_span,
        "subject_bbox": subject_bbox,
        "bottom_15_occupied": bottom_occupied,
    }


def measure_video_segment_metrics(
    video_path: Path, start_sec: float, end_sec: float
) -> dict[str, Any]:
    """用 OpenCV 计算片段锐度、亮度、帧间抖动并找出最稳高光时刻与代表帧。"""
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    sample_times = np.linspace(start_sec, max(start_sec, end_sec - 0.05), num=min(12, max(4, int((end_sec - start_sec) * 2))))

    sharpness_vals: list[float] = []
    luma_vals: list[float] = []
    motion_vals: list[float] = []
    hist_vec: np.ndarray | None = None
    prev_gray: np.ndarray | None = None
    best_frame: np.ndarray | None = None
    best_score = -1.0
    best_t = (start_sec + end_sec) / 2.0

    for t in sample_times:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        small = cv2.resize(frame, (320, 180))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        luma = float(gray.mean())
        sharpness_vals.append(sharp)
        luma_vals.append(luma)

        motion = 0.0
        if prev_gray is not None:
            motion = float(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)).mean())
            motion_vals.append(motion)
        prev_gray = gray

        frame_score = sharp - motion * 4.0
        if frame_score > best_score:
            best_score = frame_score
            best_frame = frame
            best_t = float(t)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            h = cv2.calcHist([hsv], [0, 1], None, [8, 4], [0, 180, 0, 256]).flatten()
            norm = float(np.linalg.norm(h)) or 1.0
            hist_vec = h / norm

    cap.release()
    return {
        "sharpness": round(float(np.median(sharpness_vals)) if sharpness_vals else 0.0, 2),
        "luma": round(float(np.mean(luma_vals)) if luma_vals else 128.0, 2),
        "shake_score": round(float(np.percentile(motion_vals, 85)) if motion_vals else 0.0, 2),
        "highlight_peak_sec": round(best_t, 3),
        "best_frame": best_frame,
        "hist": hist_vec.tolist() if hist_vec is not None else [],
    }


def analyze_audio_segment(
    src_video: Path, start_sec: float, end_sec: float, *, run_whisper: bool
) -> dict[str, Any]:
    """提取片段音轨测峰值/响度，并在峰值足够时跑 mlx-whisper 做音频救援检测。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        wav = Path(tmpdir) / "seg.wav"
        cmd = [
            tool_path("ffmpeg"),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{start_sec:.3f}",
            "-to",
            f"{end_sec:.3f}",
            "-i",
            str(src_video),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(wav),
        ]
        proc = run_cmd(cmd, check=False)
        if proc.returncode != 0 or not wav.exists():
            return {"rms_db": -90.0, "peak_db": -90.0, "has_speech": False, "transcript": ""}

        samples, _ = librosa.load(str(wav), sr=16000, mono=True)
        if samples.size == 0:
            return {"rms_db": -90.0, "peak_db": -90.0, "has_speech": False, "transcript": ""}
        rms = float(np.sqrt(np.mean(samples**2)) + 1e-9)
        peak = float(np.max(np.abs(samples)) + 1e-9)
        rms_db = round(20.0 * math.log10(rms), 2)
        peak_db = round(20.0 * math.log10(peak), 2)

        transcript = ""
        has_speech = False
        if run_whisper and peak_db > -30.0:
            import mlx_whisper

            res = mlx_whisper.transcribe(
                str(wav),
                path_or_hf_repo="mlx-community/whisper-small-mlx",
                language="zh",
            )
            transcript = str(res.get("text", "")).strip()
            has_speech = len(transcript) >= 3

        return {
            "rms_db": rms_db,
            "peak_db": peak_db,
            "has_speech": has_speech,
            "transcript": transcript,
        }


def split_video_candidates(video_path: Path, duration: float, min_sec: float, max_sec: float) -> list[tuple[float, float]]:
    """用 PySceneDetect 切镜，再掐去起拍/停拍首尾抖动并切分超长镜头。"""
    if duration <= min_sec:
        return [(0.0, duration)] if duration >= 0.8 else []

    raw_ranges: list[tuple[float, float]] = []
    try:
        scenes = detect(str(video_path), ContentDetector(threshold=28.0))
        for s_start, s_end in scenes:
            raw_ranges.append((s_start.get_seconds(), s_end.get_seconds()))
    except Exception:
        raw_ranges = []

    if not raw_ranges:
        raw_ranges = [(0.0, duration)]

    result: list[tuple[float, float]] = []
    for s0, s1 in raw_ranges:
        seg_len = s1 - s0
        if seg_len < min_sec:
            continue
        # 仅在镜头足够长时掐头去尾各 0.4s，保留前后余量作为 head/tail_handle
        trim = 0.4 if seg_len >= min_sec + 1.0 else 0.0
        a, b = s0 + trim, s1 - trim
        if b - a <= max_sec:
            result.append((round(a, 3), round(b, 3)))
        else:
            cursor = a
            while cursor + min_sec <= b:
                nxt = min(b, cursor + max_sec)
                if nxt - cursor >= min_sec:
                    result.append((round(cursor, 3), round(nxt, 3)))
                cursor = nxt
    return result


def haversine_m(gps1: list[float] | None, gps2: list[float] | None) -> float:
    if not gps1 or not gps2:
        return 0.0
    lat1, lon1, lat2, lon2 = map(math.radians, [*gps1, *gps2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371000.0 * math.asin(min(1.0, math.sqrt(a)))


def assign_clusters(clips: list[dict[str, Any]], max_gap_min: float, max_gps_m: float) -> None:
    """按拍摄时间、GPS 与色彩直方图余弦相似度聚类，便于后续选优去重与双联排版。"""
    cluster_id = 0
    prev: dict[str, Any] | None = None
    for clip in clips:
        if prev is None:
            clip["cluster_id"] = f"c_{cluster_id:03d}"
            prev = clip
            continue
        dt_min = abs(clip["capture_ts"] - prev["capture_ts"]) / 60.0
        dist_m = haversine_m(clip.get("gps"), prev.get("gps"))
        h1, h2 = np.asarray(clip.get("hist", [])), np.asarray(prev.get("hist", []))
        sim = float(np.dot(h1, h2)) if h1.size and h1.size == h2.size else 0.5
        if dt_min <= max_gap_min and dist_m <= max_gps_m and sim >= 0.72:
            clip["cluster_id"] = prev["cluster_id"]
        else:
            cluster_id += 1
            clip["cluster_id"] = f"c_{cluster_id:03d}"
        prev = clip


def render_rejected_contact_sheet(rejected: list[dict[str, Any]], out_path: Path) -> None:
    """为淘汰片段生成带 ID 与淘汰理由的联系表，支持用户随时人工捞回。"""
    if not rejected:
        return
    cols = 4
    tw, th = 320, 210
    rows = math.ceil(len(rejected) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    font = (
        ImageFont.truetype(str(DEFAULT_FONT_FILE), 15)
        if DEFAULT_FONT_FILE.exists()
        else ImageFont.load_default()
    )

    for i, clip in enumerate(rejected):
        r, c = divmod(i, cols)
        x0, y0 = c * tw, r * th
        thumb_path = Path(clip["thumb_path"])
        if thumb_path.exists():
            with Image.open(thumb_path) as im:
                im = im.convert("RGB")
                im.thumbnail((tw - 10, th - 42), Image.Resampling.LANCZOS)
                sheet.paste(im, (x0 + 5, y0 + 5))
        label = f"{clip['clip_id']} | {clip.get('reject_reason', '')}"
        draw.text((x0 + 8, y0 + th - 32), label[:36], fill=(235, 235, 235), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=85)


def analyze_bgm(bgm_path: Path) -> dict[str, Any]:
    """用 FFmpeg 统一解码后由 librosa 提取 BGM 节拍、BPM 与能量情绪段落（intro/verse/chorus/outro）。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_wav = decode_audio_to_wav(bgm_path, Path(tmpdir) / "bgm_22k.wav", sr=22050, mono=True)
        y, sr = librosa.load(str(tmp_wav), sr=22050, mono=True)
    duration = float(len(y) / sr)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    bpm = float(np.asarray(tempo).reshape(-1)[0]) if np.size(tempo) else 100.0
    beats = [round(float(t), 3) for t in librosa.frames_to_time(beat_frames, sr=sr)]

    # 按 2 秒窗口计算 RMS 能量，粗分前奏/主歌/副歌/尾奏
    hop = int(sr * 2.0)
    win_rms = [float(np.sqrt(np.mean(y[i : i + hop] ** 2))) for i in range(0, len(y), hop)]
    med = float(np.median(win_rms)) if win_rms else 0.05
    p75 = float(np.percentile(win_rms, 75)) if win_rms else 0.08

    sections: list[dict[str, Any]] = []
    for idx, val in enumerate(win_rms):
        t0 = round(idx * 2.0, 2)
        t1 = round(min(duration, (idx + 1) * 2.0), 2)
        if t0 < min(6.0, duration * 0.15):
            role = "intro"
        elif t1 > max(duration - 6.0, duration * 0.85):
            role = "outro"
        elif val >= p75:
            role = "chorus"
        else:
            role = "verse"
        if sections and sections[-1]["role"] == role:
            sections[-1]["end_sec"] = t1
            sections[-1]["energy"] = round((sections[-1]["energy"] + val) / 2.0, 4)
        else:
            sections.append({"role": role, "start_sec": t0, "end_sec": t1, "energy": round(val, 4)})

    return {
        "bgm_path": str(bgm_path.resolve()),
        "duration_sec": round(duration, 3),
        "bpm": round(bpm, 1),
        "beats_sec": beats,
        "sections": sections,
        "median_energy": round(med, 4),
    }


def _clear_stale_bgm_analysis(project_dir: Path) -> None:
    """无有效 BGM 时清理旧的 bgm_analysis.json，避免下游误拾取上次分析结果。"""
    analysis_path = project_dir / "bgm_analysis.json"
    if analysis_path.exists():
        analysis_path.unlink()
        print("已清理旧的 bgm_analysis.json（当前未绑定 BGM）")


def run_bgm_analysis(
    project_dir: Path,
    *,
    bgm_path: Path | None,
    strict_missing: bool = False,
) -> dict[str, Any] | None:
    """独立解析并分析项目 BGM。

    路径解析优先级：显式 --bgm > trip.yaml 中的 bgm_path > 无 BGM。
    刻意不扫描项目目录或全局 bgm/ 盲选，防止误拾克隆干声或破坏“看片后智能推荐配乐”触发条件。
    """
    resolved_bgm = bgm_path
    from_explicit = bgm_path is not None

    if resolved_bgm is None:
        trip_path = project_dir / "trip.yaml"
        trip_cfg = load_yaml(trip_path) if trip_path.exists() else {}
        trip_bgm = str(trip_cfg.get("bgm_path", "") or "").strip()
        if trip_bgm:
            resolved_bgm = Path(trip_bgm).expanduser()

    if resolved_bgm is None:
        _clear_stale_bgm_analysis(project_dir)
        return None

    if not resolved_bgm.exists():
        _clear_stale_bgm_analysis(project_dir)
        if from_explicit or strict_missing:
            raise SystemExit(f"指定的 BGM 文件不存在: {resolved_bgm}")
        print(f"警告：trip.yaml 中的 bgm_path 不存在，已忽略并清理旧分析: {resolved_bgm}")
        return None

    bgm_info = analyze_bgm(resolved_bgm)
    save_json_atomic(project_dir / "bgm_analysis.json", bgm_info)
    print(
        f"BGM 分析完成：{resolved_bgm.name} | BPM={bgm_info['bpm']} | "
        f"时长={bgm_info['duration_sec']}s | 段落={len(bgm_info['sections'])}"
    )
    return bgm_info


def run_analyze(
    project_dir: Path,
    *,
    bgm_path: Path | None,
    style_path: Path,
    skip_whisper: bool,
    bgm_only: bool = False,
) -> None:
    project_dir.mkdir(parents=True, exist_ok=True)
    # 独立补挂/重分析 BGM 时直接早退，不读 manifest、不重跑初筛与 Whisper
    if bgm_only:
        run_bgm_analysis(project_dir, bgm_path=bgm_path, strict_missing=bool(bgm_path))
        return

    # 显式传入的 --bgm 在耗时的视频分析前先校验存在性，避免最后一步才失败
    if bgm_path is not None and not bgm_path.exists():
        raise SystemExit(f"指定的 BGM 文件不存在: {bgm_path}")

    style = load_style(style_path)
    funnel = style["funnel"]
    manifest = load_manifest(project_dir)
    assets: dict[str, Any] = manifest["machine"].get("assets", {})
    if not assets:
        raise SystemExit("未找到已入库素材，请先运行 01_ingest.py")

    thumbs_dir = project_dir / "proxies/thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    clips_list: list[dict[str, Any]] = []

    for asset_id, asset in assets.items():
        if asset["media_type"] == "photo":
            photo_proxy = Path(asset["vision_proxy"])
            img = cv2.imread(str(photo_proxy))
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            sharp = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)
            luma = round(float(gray.mean()), 2)
            small = cv2.resize(img, (320, 180))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            h = cv2.calcHist([hsv], [0, 1], None, [8, 4], [0, 180, 0, 256]).flatten()
            hist = (h / (float(np.linalg.norm(h)) or 1.0)).tolist()
            vision = analyze_image_vision(photo_proxy)
            clip_id = f"{asset_id}_00"
            clips_list.append(
                {
                    "clip_id": clip_id,
                    "asset_id": asset_id,
                    "media_type": "photo",
                    "src_path": asset["src_path"],
                    "vision_proxy": asset["vision_proxy"],
                    "review_proxy": asset["review_proxy"],
                    "thumb_path": str(photo_proxy),
                    "capture_time": asset["capture_time"],
                    "capture_ts": asset["capture_ts"],
                    "device": asset["device"],
                    "orientation": asset["orientation"],
                    "width": asset["width"],
                    "height": asset["height"],
                    "fps": 0.0,
                    "is_slowmo_candidate": False,
                    "color_profile": asset["color_profile"],
                    "gps": asset.get("gps"),
                    "src_in": 0.0,
                    "src_out": asset["duration_sec"],
                    "duration_sec": asset["duration_sec"],
                    "head_handle": 0.0,
                    "tail_handle": 0.0,
                    "highlight_peak_sec": asset["duration_sec"] / 2.0,
                    "sharpness": sharp,
                    "luma": luma,
                    "shake_score": 0.0,
                    "audio": {"rms_db": -90.0, "peak_db": -90.0, "has_speech": False, "transcript": ""},
                    "audio_highlight": False,
                    "vision": vision,
                    "hist": hist,
                }
            )
        else:
            proxy_vid = Path(asset["vision_proxy"] or asset["src_path"])
            segs = split_video_candidates(
                proxy_vid,
                asset["duration_sec"],
                float(funnel["min_clip_sec"]),
                float(funnel["max_clip_sec"]),
            )
            for s_idx, (s0, s1) in enumerate(segs):
                clip_id = f"{asset_id}_{s_idx:02d}"
                metrics = measure_video_segment_metrics(proxy_vid, s0, s1)
                thumb_path = thumbs_dir / f"{clip_id}.jpg"
                if metrics["best_frame"] is not None:
                    cv2.imwrite(str(thumb_path), metrics["best_frame"])
                vision = analyze_image_vision(thumb_path) if thumb_path.exists() else {}
                audio_info = (
                    analyze_audio_segment(Path(asset["src_path"]), s0, s1, run_whisper=not skip_whisper)
                    if asset["has_audio"]
                    else {"rms_db": -90.0, "peak_db": -90.0, "has_speech": False, "transcript": ""}
                )
                audio_rescue = bool(
                    audio_info["has_speech"] or audio_info["peak_db"] >= float(funnel["audio_rescue_peak_db"])
                )
                clips_list.append(
                    {
                        "clip_id": clip_id,
                        "asset_id": asset_id,
                        "media_type": "video",
                        "src_path": asset["src_path"],
                        "vision_proxy": asset["vision_proxy"],
                        "review_proxy": asset["review_proxy"],
                        "thumb_path": str(thumb_path),
                        "capture_time": asset["capture_time"],
                        "capture_ts": asset["capture_ts"] + s0,
                        "device": asset["device"],
                        "orientation": asset["orientation"],
                        "width": asset["width"],
                        "height": asset["height"],
                        "fps": asset["fps"],
                        "is_slowmo_candidate": asset["is_slowmo_candidate"],
                        "color_profile": asset["color_profile"],
                        "gps": asset.get("gps"),
                        "src_in": s0,
                        "src_out": s1,
                        "duration_sec": round(s1 - s0, 3),
                        "head_handle": round(s0, 3),
                        "tail_handle": round(max(0.0, asset["duration_sec"] - s1), 3),
                        "highlight_peak_sec": metrics["highlight_peak_sec"],
                        "sharpness": metrics["sharpness"],
                        "luma": metrics["luma"],
                        "shake_score": metrics["shake_score"],
                        "audio": audio_info,
                        "audio_highlight": audio_rescue,
                        "vision": vision,
                        "hist": metrics["hist"],
                    }
                )

    clips_list.sort(key=lambda c: c["capture_ts"])
    assign_clusters(
        clips_list,
        float(style["reframing"]["portrait_in_landscape_modes"]["multi_photo_cluster"]["max_gap_minutes"]),
        float(style["reframing"]["portrait_in_landscape_modes"]["multi_photo_cluster"]["max_gps_meters"]),
    )

    # 三级漏斗第一级初筛：视觉评分 + 音频救援豁免 + 夜景/慢动作放宽 + 30 分钟行程桶兜底
    min_sharp = float(funnel["min_sharpness_laplacian"])
    max_shake = float(funnel["max_shake_score"])
    night_factor = float(funnel["night_sharpness_factor"])
    bucket_sec = float(funnel["timeline_bucket_minutes"]) * 60.0

    for c in clips_list:
        is_night = c["luma"] < 55.0
        eff_sharp = min_sharp * (night_factor if is_night else 1.0)
        eff_shake = max_shake * (1.35 if c["is_slowmo_candidate"] else 1.0)
        reasons: list[str] = []
        if c["sharpness"] < eff_sharp:
            reasons.append("模糊")
        if c["shake_score"] > eff_shake:
            reasons.append("画面晃动")

        c["tech_score"] = round(
            min(100.0, c["sharpness"] * 0.4) - c["shake_score"] * 2.5 + (20.0 if c["audio_highlight"] else 0.0),
            2,
        )
        if not reasons:
            c["funnel_status"] = "candidate"
            c["reject_reason"] = ""
        elif c["audio_highlight"]:
            c["funnel_status"] = "candidate"
            c["reject_reason"] = "音频救援豁免(" + "+".join(reasons) + ")"
        else:
            c["funnel_status"] = "rejected"
            c["reject_reason"] = "+".join(reasons)

    # 行程时间桶兜底：每 30 分钟至少保 1 段最高分镜头，防断档
    if clips_list:
        t_base = clips_list[0]["capture_ts"]
        buckets: dict[int, list[dict[str, Any]]] = {}
        for c in clips_list:
            b_idx = int((c["capture_ts"] - t_base) // bucket_sec)
            buckets.setdefault(b_idx, []).append(c)
        for group in buckets.values():
            if not any(x["funnel_status"] == "candidate" for x in group):
                best = max(group, key=lambda x: x["tech_score"])
                best["funnel_status"] = "candidate"
                best["reject_reason"] = "时间桶保底保留"

    candidates = [c for c in clips_list if c["funnel_status"] == "candidate"]
    rejected = [c for c in clips_list if c["funnel_status"] == "rejected"]

    # 剔除临时 hist 向量再写 manifest
    clips_dict: dict[str, Any] = {}
    for c in clips_list:
        clean = {k: v for k, v in c.items() if k != "hist"}
        clips_dict[c["clip_id"]] = clean

    save_manifest_machine_only(
        project_dir,
        clips=clips_dict,
        meta={
            "clip_total": len(clips_list),
            "candidate_count": len(candidates),
            "rejected_count": len(rejected),
        },
    )

    if rejected:
        render_rejected_contact_sheet(rejected, project_dir / "rejected_contact_sheet.jpg")

    # 打包多模态看片批次（每批 <=18 段且总时长 <=90s）
    max_per_batch = int(funnel["max_candidates_per_batch"])
    max_batch_sec = float(funnel["max_batch_total_sec"])
    batches: list[dict[str, Any]] = []
    cur_items: list[dict[str, Any]] = []
    cur_sec = 0.0
    for c in candidates:
        item_dur = c["duration_sec"] if c["media_type"] == "video" else 1.0
        if cur_items and (len(cur_items) >= max_per_batch or cur_sec + item_dur > max_batch_sec):
            batches.append({"batch_id": f"batch_{len(batches)+1:02d}", "total_sec": round(cur_sec, 2), "clips": cur_items})
            cur_items, cur_sec = [], 0.0
        cur_items.append(
            {
                "clip_id": c["clip_id"],
                "media_type": c["media_type"],
                "vision_proxy": c["vision_proxy"],
                "thumb_path": c["thumb_path"],
                "src_in": c["src_in"],
                "src_out": c["src_out"],
                "duration_sec": c["duration_sec"],
                "orientation": c["orientation"],
                "audio_highlight": c["audio_highlight"],
                "transcript": c["audio"]["transcript"],
            }
        )
        cur_sec += item_dur
    if cur_items:
        batches.append({"batch_id": f"batch_{len(batches)+1:02d}", "total_sec": round(cur_sec, 2), "clips": cur_items})

    save_json_atomic(
        project_dir / "candidate_batches.json",
        {
            "total_candidates": len(candidates),
            "delegate_to_flash_subagent": len(candidates) > 40 or len(batches) > 2,
            "batches": batches,
        },
    )

    run_bgm_analysis(project_dir, bgm_path=bgm_path, strict_missing=bool(bgm_path))

    print(
        f"分析完成：总切片 {len(clips_list)} 段 -> 候选 {len(candidates)} 段（{len(batches)} 批）| "
        f"淘汰 {len(rejected)} 段（已留联系表可捞回）"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="步骤 2：稳态切段、初筛漏斗、Vision 检测与 BGM 分析")
    parser.add_argument("--project", required=True, help="项目工作目录")
    parser.add_argument("--bgm", default="", help="可选 BGM 音频路径")
    parser.add_argument("--style", default=str(DEFAULT_STYLE_PATH), help="风格配置 YAML")
    parser.add_argument("--skip-whisper", action="store_true", help="跳过现场口播 Whisper 转写（快速调试用）")
    parser.add_argument("--bgm-only", action="store_true", help="仅分析或清理项目 BGM，不重跑素材初筛与 Whisper")
    args = parser.parse_args()

    run_analyze(
        Path(args.project).expanduser(),
        bgm_path=Path(args.bgm).expanduser() if args.bgm else None,
        style_path=Path(args.style).expanduser(),
        skip_whisper=args.skip_whisper,
        bgm_only=args.bgm_only,
    )


if __name__ == "__main__":
    main()
