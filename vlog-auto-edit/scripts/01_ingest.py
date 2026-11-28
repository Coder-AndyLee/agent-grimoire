#!/usr/bin/env python3
"""步骤 1：双机素材入库、时区校准、色彩/慢动作标记与 480p/720p 双档代理生成。

核心契约：
- 视频真实方向只认 ffprobe displaymatrix 旋转，不盲信 coded width/height。
- MP4 UTC creation_time 自动转为本机本地时区（默认 +08:00），与照片本地 EXIF 对齐。
- 不对原片全量重编码；仅生成 480p 烧录 clip_id+时间码的看片代理，以及 720p 审片代理。
- 重跑仅更新 media_manifest.json 的 machine 分区，保留已有 semantic 判断。
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
import pillow_heif

from common import (
    DEFAULT_FONT_FILE,
    DEFAULT_STYLE_PATH,
    PHOTO_EXTS,
    VIDEO_EXTS,
    fast_content_id,
    load_style,
    load_yaml,
    run_cmd,
    run_exiftool_json,
    run_ffprobe_json,
    save_manifest_machine_only,
    save_yaml,
    tool_path,
)

pillow_heif.register_heif_opener()

LOCAL_TZ = timezone(timedelta(hours=8))


def parse_fraction(raw: str | None) -> float:
    if not raw:
        return 0.0
    if "/" in raw:
        num, den = raw.split("/", 1)
        den_f = float(den)
        return float(num) / den_f if den_f else 0.0
    return float(raw)


def extract_display_rotation(vstream: dict[str, Any]) -> int:
    """从 ffprobe displaymatrix 或 rotate tag 读取视频真实旋转角度。"""
    for side in vstream.get("side_data_list", []):
        if "rotation" in side:
            return int(round(float(side["rotation"]))) % 360
    rot = vstream.get("tags", {}).get("rotate")
    return int(round(float(rot))) % 360 if rot else 0


def detect_device(make: str, model: str, filename: str) -> str:
    joined = f"{make} {model} {filename}".lower()
    if "dji" in joined or "osmo" in joined or "pocket" in joined or filename.upper().startswith("DJI_"):
        return "dji_pocket"
    if "xiaomi" in joined or "redmi" in joined or "leica" in joined or filename.upper().startswith(("PXL_", "VID_", "IMG_")):
        return "xiaomi_phone"
    return "other"


def parse_capture_datetime(
    exif: dict[str, Any],
    ffprobe_tags: dict[str, Any],
    path: Path,
    device: str,
    device_offsets: dict[str, float],
) -> tuple[str, float]:
    """统一将视频 UTC 与照片本地 EXIF 解析为带 +08:00 的本地时间，并应用设备时钟偏差修正。"""
    dt: datetime | None = None

    raw_video_ct = ffprobe_tags.get("creation_time")
    if raw_video_ct:
        try:
            iso = str(raw_video_ct).replace("Z", "+00:00")
            parsed = datetime.fromisoformat(iso)
            dt = parsed.astimezone(LOCAL_TZ) if parsed.tzinfo else parsed.replace(tzinfo=LOCAL_TZ)
        except ValueError:
            dt = None

    if dt is None:
        for key in ("DateTimeOriginal", "CreateDate", "MediaCreateDate"):
            val = exif.get(key)
            if not val:
                continue
            s = str(val).strip()
            m = re.match(r"(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})([+-]\d{2}:\d{2}|Z)?", s)
            if m:
                y, mo, d, hh, mm, ss, tz_s = m.groups()
                base = datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss))
                if tz_s == "Z":
                    dt = base.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
                elif tz_s:
                    sign = 1 if tz_s[0] == "+" else -1
                    th, tm = int(tz_s[1:3]), int(tz_s[4:6])
                    dt = base.replace(tzinfo=timezone(timedelta(hours=sign * th, minutes=sign * tm))).astimezone(LOCAL_TZ)
                else:
                    dt = base.replace(tzinfo=LOCAL_TZ)
                break

    if dt is None:
        dt = datetime.fromtimestamp(path.stat().st_mtime, tz=LOCAL_TZ)

    offset_sec = float(device_offsets.get(device, 0.0))
    if offset_sec:
        dt = dt + timedelta(seconds=offset_sec)
    return dt.isoformat(), dt.timestamp()


def classify_color_profile(vstream: dict[str, Any], device: str, pocket_color: str) -> str:
    transfer = str(vstream.get("color_transfer", "")).lower()
    if "arib-std-b67" in transfer or "hlg" in transfer:
        return "hlg"
    if "smpte2084" in transfer or "pq" in transfer:
        return "pq"
    if device == "dji_pocket" and pocket_color in ("dlog_m", "baked_nc", "bt709"):
        return pocket_color
    return "bt709"


def make_video_proxy(
    src: Path,
    dst: Path,
    *,
    target_height: int,
    burn_label: str | None = None,
    color_profile: str = "bt709",
) -> None:
    """生成轻量 480p 看片代理（可烧录 clip_id + 源时间码）或 720p 审片代理。"""
    if dst.exists() and dst.stat().st_size > 1024:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)

    filters: list[str] = []
    pre_args: list[str] = []
    if color_profile in ("hlg", "pq"):
        pre_args = ["-init_hw_device", "vulkan=vk", "-filter_hw_device", "vk"]
        filters.append(
            "libplacebo=tonemapping=hable:colorspace=bt709:color_primaries=bt709:color_trc=bt709:format=yuv420p"
        )

    filters.append(f"scale=-2:{target_height}")

    if burn_label:
        safe_label = burn_label.replace(":", r"\:").replace("'", "")
        font_opt = f":fontfile='{DEFAULT_FONT_FILE}'" if DEFAULT_FONT_FILE.exists() else ""
        filters.append(
            f"drawtext=text='{safe_label} %{{pts\\:hms}}'{font_opt}"
            ":x=12:y=12:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=4"
        )

    cmd = [
        tool_path("ffmpeg"),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        *pre_args,
        "-i",
        str(src),
        "-vf",
        ",".join(filters),
        "-c:v",
        "h264_videotoolbox",
        "-b:v",
        "1200k" if target_height <= 480 else "2800k",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-b:a",
        "96k",
        str(dst),
    ]
    run_cmd(cmd)


def make_photo_proxy(src: Path, dst: Path, max_side: int = 1600) -> tuple[int, int]:
    """矫正照片 EXIF 方向并转换 HEIC/PNG 为标准 RGB 代理 JPG，返回原图真实宽高。"""
    with Image.open(src) as img:
        img = ImageOps.exif_transpose(img)
        orig_w, orig_h = img.size
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            preview = img.convert("RGB")
            preview.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            preview.save(dst, format="JPEG", quality=88)
    return orig_w, orig_h


def ingest_directory(
    input_dir: Path,
    project_dir: Path,
    *,
    style_path: Path,
    city: str,
    pocket_color: str,
    pocket_offset_sec: float,
    skip_proxies: bool,
) -> dict[str, Any]:
    style = load_style(style_path)
    project_dir.mkdir(parents=True, exist_ok=True)

    trip_path = project_dir / "trip.yaml"
    trip_cfg = load_yaml(trip_path) if trip_path.exists() else {}
    trip_cfg.setdefault("trip_name", project_dir.name)
    trip_cfg["input_dir"] = str(input_dir.resolve())
    trip_cfg.setdefault("city", city)
    trip_cfg.setdefault("style", str(style_path.resolve()))
    trip_cfg.setdefault("canvas_mode", style["canvas"]["default_mode"])
    trip_cfg.setdefault("pocket_color", pocket_color)
    trip_cfg.setdefault("device_time_offset_sec", {"dji_pocket": pocket_offset_sec, "xiaomi_phone": 0.0})
    if city:
        trip_cfg["city"] = city
    if pocket_color:
        trip_cfg["pocket_color"] = pocket_color
    if pocket_offset_sec:
        trip_cfg["device_time_offset_sec"]["dji_pocket"] = pocket_offset_sec
    save_yaml(trip_path, trip_cfg)

    media_files = sorted(
        p for p in input_dir.rglob("*")
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in (VIDEO_EXTS | PHOTO_EXTS)
    )
    if not media_files:
        raise SystemExit(f"输入目录中未找到任何视频或照片素材: {input_dir}")

    exif_map = run_exiftool_json(media_files)
    vision_h = int(style["canvas"].get("vision_proxy_height", 480))
    review_h = int(style["canvas"].get("review_proxy_height", 720))

    assets: dict[str, Any] = {}
    for idx, src in enumerate(media_files, 1):
        resolved = src.resolve()
        ext = src.suffix.lower()
        is_video = ext in VIDEO_EXTS
        exif = exif_map.get(str(resolved), {})
        make = str(exif.get("Make", ""))
        model = str(exif.get("Model", ""))
        device = detect_device(make, model, src.name)
        asset_id = f"{'v' if is_video else 'p'}_{fast_content_id(resolved)}"

        gps_lat = exif.get("GPSLatitude")
        gps_lon = exif.get("GPSLongitude")
        focal = exif.get("FocalLengthIn35mmFormat") or exif.get("FocalLength")

        if is_video:
            probe = run_ffprobe_json(resolved)
            streams = probe.get("streams", [])
            vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
            if vstream is None:
                continue
            astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
            rot = extract_display_rotation(vstream)
            coded_w, coded_h = int(vstream["width"]), int(vstream["height"])
            disp_w, disp_h = (coded_h, coded_w) if rot in (90, 270) else (coded_w, coded_h)
            fps = parse_fraction(vstream.get("avg_frame_rate") or vstream.get("r_frame_rate"))
            duration = float(probe.get("format", {}).get("duration") or vstream.get("duration") or 0.0)
            color_profile = classify_color_profile(vstream, device, trip_cfg["pocket_color"])
            cap_iso, cap_ts = parse_capture_datetime(
                exif,
                probe.get("format", {}).get("tags", {}),
                resolved,
                device,
                trip_cfg["device_time_offset_sec"],
            )

            vision_proxy = project_dir / "proxies/vision" / f"{asset_id}_480p.mp4"
            review_proxy = project_dir / "proxies/review" / f"{asset_id}_720p.mp4"
            if not skip_proxies:
                make_video_proxy(
                    resolved,
                    vision_proxy,
                    target_height=vision_h,
                    burn_label=asset_id,
                    color_profile=color_profile,
                )
                make_video_proxy(
                    resolved,
                    review_proxy,
                    target_height=review_h,
                    burn_label=None,
                    color_profile=color_profile,
                )

            assets[asset_id] = {
                "asset_id": asset_id,
                "media_type": "video",
                "src_path": str(resolved),
                "filename": src.name,
                "device": device,
                "capture_time": cap_iso,
                "capture_ts": cap_ts,
                "width": disp_w,
                "height": disp_h,
                "rotation": rot,
                "orientation": "landscape" if disp_w >= disp_h else "portrait",
                "fps": round(fps, 3),
                "is_slowmo_candidate": fps >= 95.0,
                "duration_sec": round(duration, 3),
                "has_audio": astream is not None,
                "color_profile": color_profile,
                "gps": [float(gps_lat), float(gps_lon)] if gps_lat is not None and gps_lon is not None else None,
                "vision_proxy": str(vision_proxy) if vision_proxy.exists() else None,
                "review_proxy": str(review_proxy) if review_proxy.exists() else None,
            }
        else:
            photo_proxy = project_dir / "proxies/photos" / f"{asset_id}.jpg"
            orig_w, orig_h = make_photo_proxy(resolved, photo_proxy)
            cap_iso, cap_ts = parse_capture_datetime(
                exif, {}, resolved, device, trip_cfg["device_time_offset_sec"]
            )
            assets[asset_id] = {
                "asset_id": asset_id,
                "media_type": "photo",
                "src_path": str(resolved),
                "filename": src.name,
                "device": device,
                "capture_time": cap_iso,
                "capture_ts": cap_ts,
                "width": orig_w,
                "height": orig_h,
                "rotation": 0,
                "orientation": "landscape" if orig_w >= orig_h else "portrait",
                "fps": 0.0,
                "is_slowmo_candidate": False,
                "duration_sec": float(style["reframing"]["portrait_in_landscape_modes"]["single_photo"]["duration_sec"]),
                "has_audio": False,
                "color_profile": "bt709",
                "gps": [float(gps_lat), float(gps_lon)] if gps_lat is not None and gps_lon is not None else None,
                "focal_mm": str(focal) if focal else "",
                "camera_label": f"{make} {model}".strip(),
                "vision_proxy": str(photo_proxy),
                "review_proxy": str(photo_proxy),
            }
        print(f"[{idx}/{len(media_files)}] 入库 {asset_id} ({assets[asset_id]['media_type']}, {assets[asset_id]['orientation']}, {assets[asset_id]['color_profile']})")

    # 按真实校准拍摄时间排序存盘
    ordered = dict(sorted(assets.items(), key=lambda kv: kv[1]["capture_ts"]))
    return save_manifest_machine_only(
        project_dir,
        assets=ordered,
        meta={
            "ingested_at": datetime.now(LOCAL_TZ).isoformat(),
            "input_dir": str(input_dir.resolve()),
            "asset_count": len(ordered),
            "proxy_spec": {"vision_h": vision_h, "review_h": review_h},
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="步骤 1：双机素材入库与代理生成")
    parser.add_argument("--input-dir", required=True, help="出行原始素材文件夹")
    parser.add_argument("--project", required=True, help="项目工作目录（如 projects/kyoto）")
    parser.add_argument("--style", default=str(DEFAULT_STYLE_PATH), help="风格配置 YAML")
    parser.add_argument("--city", default="", help="出行城市/地点名（用于 EXIF 字卡）")
    parser.add_argument(
        "--pocket-color",
        choices=["bt709", "dlog_m", "baked_nc"],
        default="bt709",
        help="Pocket 4P 本次拍摄色彩模式（用于防止机内 NC 二次套 LUT）",
    )
    parser.add_argument("--pocket-offset-sec", type=float, default=0.0, help="Pocket 时钟偏差修正秒数")
    parser.add_argument("--skip-proxies", action="store_true", help="跳过视频代理生成（仅重扫元数据）")
    args = parser.parse_args()

    manifest = ingest_directory(
        Path(args.input_dir).expanduser(),
        Path(args.project).expanduser(),
        style_path=Path(args.style).expanduser(),
        city=args.city,
        pocket_color=args.pocket_color,
        pocket_offset_sec=args.pocket_offset_sec,
        skip_proxies=args.skip_proxies,
    )
    print(f"入库完成：{manifest['machine']['asset_count']} 个素材 -> {Path(args.project) / 'media_manifest.json'}")


if __name__ == "__main__":
    main()
