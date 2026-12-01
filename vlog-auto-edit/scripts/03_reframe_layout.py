#!/usr/bin/env python3
"""步骤 3：横竖屏双模式排版引擎与素材预渲染。

支持 3 种画布模式：
- landscape_compat（日常主力）：16:9 横屏主画布兼容竖屏（横片直出 + 竖照 Pillow 纸感画册 PNG + 竖视频低饱和暗房框）。
- pure_landscape / pure_portrait：调用 Apple Vision 主体框做静态锁死安全裁切；
  触发“双人宽距 / 裁切损失 >60% / 放大 >1.5x”红线时自动安全降级为暖炭黑居中留白框。
"""

from __future__ import annotations

import argparse
import colorsys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
import pillow_heif

from common import (
    DEFAULT_FONT_FILE,
    DEFAULT_STYLE_PATH,
    load_json,
    load_manifest,
    load_style,
    load_yaml,
    save_json_atomic,
    scale_px,
)

pillow_heif.register_heif_opener()


def parse_hex_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def compute_muted_darkroom_hex(thumb_path: Path, max_sat: float, light_range: list[float]) -> str:
    """提取画面边缘均值色，压低饱和度与亮度生成低饱和哑光暗房底色，杜绝廉价模糊背景。"""
    if not thumb_path.exists():
        return "#141413"
    img = cv2.imread(str(thumb_path))
    if img is None:
        return "#141413"
    h, w = img.shape[:2]
    band = max(4, min(h, w) // 10)
    border = np.concatenate(
        [
            img[:band, :, :].reshape(-1, 3),
            img[-band:, :, :].reshape(-1, 3),
            img[:, :band, :].reshape(-1, 3),
            img[:, -band:, :].reshape(-1, 3),
        ],
        axis=0,
    )
    b, g, r = border.mean(axis=0) / 255.0
    hue, light, sat = colorsys.rgb_to_hls(float(r), float(g), float(b))
    sat = min(sat, max_sat)
    light = max(light_range[0], min(light_range[1], light * 0.35))
    rr, gg, bb = colorsys.hls_to_rgb(hue, light, sat)
    return f"#{int(rr * 255):02X}{int(gg * 255):02X}{int(bb * 255):02X}"


def render_paper_gallery_png(
    src_photo: Path,
    out_png: Path,
    *,
    canvas_w: int,
    canvas_h: int,
    is_night: bool,
    style_cfg: dict[str, Any],
    exif_caption: str,
) -> Path:
    """用 Pillow 整帧预渲染日系纸感画册 PNG（照片 + 微颗粒纸底 + 细框 + 右下角 EXIF 字卡）。"""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    bg_hex = style_cfg["bg_night"] if is_night else style_cfg["bg_day"]
    bg_rgb = parse_hex_rgb(bg_hex)
    border_rgb = parse_hex_rgb(style_cfg["border_color"])

    # 生成轻微单色胶片颗粒纸底
    rng = np.random.default_rng(abs(hash(src_photo.name)) % (2**32))
    grain_amp = 255.0 * (float(style_cfg.get("grain_pct", 1.5)) / 100.0)
    noise = rng.normal(0.0, grain_amp, (canvas_h, canvas_w, 1))
    base = np.full((canvas_h, canvas_w, 3), bg_rgb, dtype=np.float32) + noise
    canvas = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), mode="RGB")

    with Image.open(src_photo) as raw_im:
        photo = ImageOps.exif_transpose(raw_im).convert("RGB")
        target_h = int(canvas_h * float(style_cfg.get("height_ratio", 0.80)))
        max_w = int(canvas_w * 0.86)
        scale = min(target_h / photo.height, max_w / photo.width)
        new_w, new_h = max(2, int(photo.width * scale)), max(2, int(photo.height * scale))
        photo = photo.resize((new_w, new_h), Image.Resampling.LANCZOS)

    px = (canvas_w - new_w) // 2
    py = (canvas_h - new_h) // 2
    border = scale_px(float(style_cfg.get("border_px", 2)), canvas_h)

    draw = ImageDraw.Draw(canvas)
    draw.rectangle(
        [px - border, py - border, px + new_w + border - 1, py + new_h + border - 1],
        fill=border_rgb,
    )
    canvas.paste(photo, (px, py))

    if exif_caption:
        font_px = scale_px(float(style_cfg.get("exif_card_px", 20)), canvas_h)
        font = (
            ImageFont.truetype(str(DEFAULT_FONT_FILE), font_px)
            if DEFAULT_FONT_FILE.exists()
            else ImageFont.load_default()
        )
        text_color = (205, 200, 190) if is_night else (108, 102, 94)
        margin_x = scale_px(44, canvas_h)
        margin_y = scale_px(32, canvas_h)
        bbox = draw.textbbox((0, 0), exif_caption, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((canvas_w - tw - margin_x, canvas_h - th - margin_y), exif_caption, fill=text_color, font=font)

    canvas.save(out_png, format="PNG")
    return out_png


def compute_safe_crop_plan(
    clip: dict[str, Any],
    *,
    target_w: int,
    target_h: int,
    reframe_cfg: dict[str, Any],
) -> dict[str, Any]:
    """根据 Apple Vision 主体框计算静态安全裁切参数，触碰构图或放大红线自动降级为暖炭黑留白框。"""
    src_w, src_h = int(clip["width"]), int(clip["height"])
    target_ar = target_w / float(target_h)
    src_ar = src_w / float(src_h)

    # 方向一致或接近，直接轻微适配铺满
    if abs(src_ar - target_ar) <= 0.12:
        return {"action": "fill_scale", "crop": None, "bg_color": "#0E0E0D", "fallback_reason": ""}

    vision = clip.get("vision", {})
    face_span = float(vision.get("multi_face_span", 0.0))
    forbid = reframe_cfg["forbid_hard_crop_when"]

    # 计算最大内接裁切框尺寸
    if src_ar > target_ar:
        crop_h = src_h
        crop_w = int(round(src_h * target_ar))
    else:
        crop_w = src_w
        crop_h = int(round(src_w / target_ar))

    loss_ratio = 1.0 - (crop_w * crop_h) / float(max(1, src_w * src_h))
    upscale_ratio = max(target_w / float(max(1, crop_w)), target_h / float(max(1, crop_h)))

    if face_span > float(forbid["multi_face_span_ratio_gt"]):
        return {
            "action": "letterbox_dark",
            "crop": None,
            "bg_color": "#0E0E0D",
            "fallback_reason": f"双人跨度过大({face_span:.2f})",
        }
    if loss_ratio > float(forbid["crop_loss_ratio_gt"]):
        return {
            "action": "letterbox_dark",
            "crop": None,
            "bg_color": "#0E0E0D",
            "fallback_reason": f"裁切损失过大({loss_ratio:.0%})",
        }
    if upscale_ratio > float(reframe_cfg.get("max_upscale_ratio", 1.5)):
        return {
            "action": "letterbox_dark",
            "crop": None,
            "bg_color": "#0E0E0D",
            "fallback_reason": f"放大超限({upscale_ratio:.2f}x)",
        }

    # 主体中心锚定静态裁切窗
    sb = vision.get("subject_bbox", [0.25, 0.25, 0.5, 0.5])
    cx = (sb[0] + sb[2] / 2.0) * src_w
    cy = (sb[1] + sb[3] / 2.0) * src_h
    x0 = max(0, min(src_w - crop_w, int(round(cx - crop_w / 2.0))))
    y0 = max(0, min(src_h - crop_h, int(round(cy - crop_h / 2.0))))
    # 偶数对齐满足 yuv420 编码器要求
    crop_w -= crop_w % 2
    crop_h -= crop_h % 2
    x0 -= x0 % 2
    y0 -= y0 % 2

    return {
        "action": "static_crop",
        "crop": {"w": crop_w, "h": crop_h, "x": x0, "y": y0},
        "bg_color": "#0E0E0D",
        "fallback_reason": "",
    }


def generate_auto_draft_plan(project_dir: Path, manifest: dict[str, Any], style: dict[str, Any]) -> dict[str, Any]:
    """当尚未由 AI 生成 edit_plan.json 时，按时间线与候选片段自动兜底生成初版分镜。"""
    clips = manifest["machine"].get("clips", {})
    semantic = manifest.get("semantic", {}).get("clips", {})
    candidates = [c for c in clips.values() if c.get("funnel_status") == "candidate"]
    if not candidates:
        candidates = list(clips.values())
    candidates.sort(key=lambda c: c["capture_ts"])

    items: list[dict[str, Any]] = []
    for idx, c in enumerate(candidates, 1):
        sem = semantic.get(c["clip_id"], {})
        dur = min(4.0, float(c["duration_sec"])) if c["media_type"] == "video" else float(c["duration_sec"])
        items.append(
            {
                "order": idx,
                "clip_id": c["clip_id"],
                "use_in": c["src_in"],
                "use_out": round(c["src_in"] + dur, 3),
                "slowmo_factor": 2.0 if c.get("is_slowmo_candidate") else 1.0,
                "role": sem.get("role", "story"),
                "note": sem.get("summary", ""),
            }
        )

    plan = {
        "schema_version": "2.1",
        "canvas_mode": load_yaml(project_dir / "trip.yaml").get("canvas_mode", style["canvas"]["default_mode"]),
        "bgm_path": (load_json(project_dir / "bgm_analysis.json") or {}).get("bgm_path", ""),
        "bgm_offset_sec": 0.0,
        "timeline": items,
        "narration_blocks": [],
    }
    save_json_atomic(project_dir / "edit_plan.json", plan)
    return plan


def _resolve_bgm_path(
    edit_plan: dict[str, Any],
    trip_cfg: dict[str, Any],
    project_dir: Path,
) -> str:
    """按 edit_plan -> trip.yaml -> bgm_analysis.json 依次回退解析 BGM 路径。"""
    if edit_plan.get("bgm_enabled") is False:
        return ""
    bgm_analysis = load_json(project_dir / "bgm_analysis.json") or {}
    candidates = [
        edit_plan.get("bgm_path"),
        trip_cfg.get("bgm_path"),
        bgm_analysis.get("bgm_path"),
    ]
    for raw in candidates:
        text = str(raw or "").strip()
        if not text:
            continue
        p = Path(text).expanduser()
        if p.exists():
            return str(p.resolve())
        print(f"警告：BGM 路径不存在，跳过该候选 -> {p}")
    return ""


def build_layout_plan(
    project_dir: Path,
    *,
    style_path: Path,
    stage: str,
    canvas_mode_override: str,
    auto_draft: bool,
) -> dict[str, Any]:
    style = load_style(style_path)
    manifest = load_manifest(project_dir)
    trip_cfg = load_yaml(project_dir / "trip.yaml")
    plan_path = project_dir / "edit_plan.json"

    if plan_path.exists():
        edit_plan = load_json(plan_path)
    elif auto_draft:
        edit_plan = generate_auto_draft_plan(project_dir, manifest, style)
    else:
        raise SystemExit(f"缺少分镜文件 {plan_path}（可由 AI 生成或加 --auto-draft 自动生成初版）")

    canvas_mode = canvas_mode_override or edit_plan.get("canvas_mode") or style["canvas"]["default_mode"]
    is_portrait_canvas = canvas_mode == "pure_portrait"
    if stage == "preview":
        res_key = "preview_portrait_resolution" if is_portrait_canvas else "preview_landscape_resolution"
    else:
        res_key = "portrait_resolution" if is_portrait_canvas else "landscape_resolution"
    canvas_w, canvas_h = [int(x) for x in style["canvas"][res_key]]

    clips_map = manifest["machine"]["clips"]
    assets_map = manifest["machine"]["assets"]
    reframe_cfg = style["reframing"]
    photo_cfg = reframe_cfg["portrait_in_landscape_modes"]["single_photo"]
    darkroom_cfg = reframe_cfg["portrait_in_landscape_modes"]["portrait_video_with_audio"]
    city = str(trip_cfg.get("city", "")).strip()

    cards_dir = project_dir / f"build/{stage}/cards"
    layout_items: list[dict[str, Any]] = []
    timeline_cursor = 0.0

    for item in edit_plan.get("timeline", []):
        cid = item["clip_id"]
        if cid not in clips_map:
            continue
        clip = clips_map[cid]
        asset = assets_map.get(clip["asset_id"], {})
        slowmo = max(1.0, float(item.get("slowmo_factor", 1.0)))
        use_in = float(item.get("use_in", clip["src_in"]))
        use_out = float(item.get("use_out", clip["src_out"]))
        out_dur = round((use_out - use_in) * slowmo, 3)

        entry: dict[str, Any] = {
            "order": item["order"],
            "clip_id": cid,
            "media_type": clip["media_type"],
            "src_path": clip["src_path"],
            "review_proxy": clip.get("review_proxy"),
            "color_profile": clip["color_profile"],
            "use_in": use_in,
            "use_out": use_out,
            "head_handle": clip.get("head_handle", 0.0),
            "tail_handle": clip.get("tail_handle", 0.0),
            "slowmo_factor": slowmo,
            "timeline_start": round(timeline_cursor, 3),
            "timeline_end": round(timeline_cursor + out_dur, 3),
            "duration_sec": out_dur,
            "bottom_15_occupied": bool(clip.get("vision", {}).get("bottom_15_occupied", False)),
            "has_audio": bool(asset.get("has_audio", False)),
        }

        if clip["media_type"] == "photo":
            if canvas_mode == "landscape_compat" or (canvas_mode == "pure_landscape" and clip["orientation"] == "portrait"):
                # 日系纸感画册整帧 PNG（Pillow 渲染）
                cap_short = str(clip["capture_time"])[:16].replace("T", " ")
                focal = f"{asset.get('focal_mm')}mm" if asset.get("focal_mm") else ""
                parts = [p for p in (city, cap_short, focal) if p]
                exif_caption = " · ".join(parts)
                card_png = cards_dir / f"{cid}.png"
                render_paper_gallery_png(
                    Path(clip["src_path"]),
                    card_png,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                    is_night=float(clip.get("luma", 128.0)) < 60.0,
                    style_cfg=photo_cfg,
                    exif_caption=exif_caption,
                )
                entry["layout"] = {
                    "action": "prerendered_png",
                    "png_path": str(card_png),
                    "fallback_reason": "",
                }
            else:
                entry["layout"] = compute_safe_crop_plan(
                    clip, target_w=canvas_w, target_h=canvas_h, reframe_cfg=reframe_cfg
                )
        else:
            if canvas_mode == "landscape_compat" and clip["orientation"] == "portrait":
                bg_hex = compute_muted_darkroom_hex(
                    Path(clip["thumb_path"]),
                    float(darkroom_cfg["bg_max_saturation"]),
                    list(darkroom_cfg["bg_lightness_range"]),
                )
                entry["layout"] = {
                    "action": "darkroom_frame",
                    "bg_color": bg_hex,
                    "height_ratio": float(darkroom_cfg["height_ratio"]),
                    "border_px": scale_px(float(darkroom_cfg["border_px"]), canvas_h),
                    "fallback_reason": "",
                }
            else:
                entry["layout"] = compute_safe_crop_plan(
                    clip, target_w=canvas_w, target_h=canvas_h, reframe_cfg=reframe_cfg
                )

        layout_items.append(entry)
        timeline_cursor += out_dur

    resolved_bgm = _resolve_bgm_path(edit_plan, trip_cfg, project_dir)
    raw_offset = edit_plan.get("bgm_offset_sec", 0.0)
    try:
        bgm_offset_sec = max(0.0, float(raw_offset or 0.0))
    except (TypeError, ValueError):
        print(f"警告：bgm_offset_sec 无效 ({raw_offset!r})，已回退为 0.0")
        bgm_offset_sec = 0.0

    out_plan = {
        "schema_version": "2.1",
        "stage": stage,
        "canvas_mode": canvas_mode,
        "canvas_w": canvas_w,
        "canvas_h": canvas_h,
        "fps": int(style["canvas"]["fps"]),
        "total_duration_sec": round(timeline_cursor, 3),
        "bgm_path": resolved_bgm,
        "bgm_offset_sec": round(bgm_offset_sec, 3),
        "items": layout_items,
    }
    save_json_atomic(project_dir / f"build/{stage}/layout_plan.json", out_plan)
    print(
        f"排版完成 [{stage} | {canvas_mode} | {canvas_w}x{canvas_h}]："
        f"{len(layout_items)} 段，总时长 {timeline_cursor:.2f}s"
    )
    return out_plan


def main() -> None:
    parser = argparse.ArgumentParser(description="步骤 3：横竖屏双模式排版与竖照画册预渲染")
    parser.add_argument("--project", required=True)
    parser.add_argument("--style", default=str(DEFAULT_STYLE_PATH))
    parser.add_argument("--stage", choices=["preview", "final"], default="preview")
    parser.add_argument("--canvas-mode", choices=["", "landscape_compat", "pure_landscape", "pure_portrait"], default="")
    parser.add_argument("--auto-draft", action="store_true", help="缺少 edit_plan.json 时按时间线自动生成初版")
    args = parser.parse_args()

    build_layout_plan(
        Path(args.project).expanduser(),
        style_path=Path(args.style).expanduser(),
        stage=args.stage,
        canvas_mode_override=args.canvas_mode,
        auto_draft=args.auto_draft,
    )


if __name__ == "__main__":
    main()
