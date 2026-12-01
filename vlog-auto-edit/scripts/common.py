"""Vlog 流水线共享底座：路径解析、工具调用、配置加载与 Manifest 双区原子读写。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import yaml

SKILL_ROOT = Path(__file__).resolve().parent.parent


def resolve_vlog_home() -> Path:
    """解析运行时工作区根目录（存放 .tools/.venv/assets/bgm/luts/projects）。

    优先级：
    1. 环境变量 VLOG_HOME（显式指定）
    2. 若技能目录自身已包含 .venv 或 .tools（本地开发就地模式），复用 SKILL_ROOT
    3. 默认 ~/vlog-studio（跨机 copy 安装 Skill 时避免更新覆盖运行时环境与素材）
    """
    env_home = os.environ.get("VLOG_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    if (SKILL_ROOT / ".venv").exists() or (SKILL_ROOT / ".tools").exists():
        return SKILL_ROOT
    return (Path.home() / "vlog-studio").resolve()


VLOG_HOME = resolve_vlog_home()
VLOG_ROOT = VLOG_HOME
SCRIPTS_DIR = SKILL_ROOT / "scripts"
TOOLS_BIN = VLOG_HOME / ".tools/env/bin"
MOLTENVK_ICD = VLOG_HOME / ".tools/env/share/vulkan/icd.d/MoltenVK_icd.json"
DEFAULT_STYLE_PATH = SKILL_ROOT / "styles/japanese-nc-essay.yaml"
FONTS_DIR = VLOG_HOME / "assets/fonts"
DEFAULT_FONT_FILE = FONTS_DIR / "LXGWWenKai-Regular.ttf"

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac"}


def tool_path(name: str) -> str:
    candidate = TOOLS_BIN / name
    return str(candidate) if candidate.exists() else name


def tool_env() -> dict[str, str]:
    """注入项目隔离工具链与 MoltenVK ICD，保证任意目录运行都能命中原生 arm64 工具。"""
    env = os.environ.copy()
    env["PATH"] = f"{TOOLS_BIN}:{env.get('PATH', '')}"
    if MOLTENVK_ICD.exists():
        env["VK_ICD_FILENAMES"] = str(MOLTENVK_ICD)
        env.setdefault("MVK_CONFIG_LOG_LEVEL", "0")
    return env


def run_cmd(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        env=tool_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def run_ffprobe_json(media_path: Path) -> dict[str, Any]:
    cmd = [
        tool_path("ffprobe"),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    proc = run_cmd(cmd)
    return json.loads(proc.stdout)


def decode_audio_to_wav(
    src_media: Path,
    dst_wav: Path,
    *,
    sr: int = 22050,
    mono: bool = True,
) -> Path:
    """统一通过项目 FFmpeg 解码任意音频（含 m4a/aac/flac/mp3）为 PCM WAV，绕开 librosa 缺 audioread 限制。"""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        tool_path("ffmpeg"),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_media),
        "-vn",
        "-ac",
        "1" if mono else "2",
        "-ar",
        str(sr),
        "-c:a",
        "pcm_s16le",
        str(dst_wav),
    ]
    proc = run_cmd(cmd, check=False)
    if proc.returncode != 0 or not dst_wav.exists():
        err = (proc.stderr or "").strip() or f"exit={proc.returncode}"
        raise RuntimeError(f"FFmpeg 解码音频失败 ({src_media.name}): {err}")
    return dst_wav


def run_exiftool_json(paths: list[Path]) -> dict[str, dict[str, Any]]:
    if not paths:
        return {}
    cmd = [
        tool_path("exiftool"),
        "-j",
        "-n",
        "-api",
        "QuickTimeUTC=1",
        *[str(p) for p in paths],
    ]
    proc = run_cmd(cmd, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    rows = json.loads(proc.stdout)
    return {str(Path(r["SourceFile"]).resolve()): r for r in rows if "SourceFile" in r}


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def save_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)
    tmp.replace(path)


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    tmp.replace(path)


def load_style(style_path: Path | None = None) -> dict[str, Any]:
    return load_yaml(style_path or DEFAULT_STYLE_PATH)


def fast_content_id(path: Path) -> str:
    """用文件大小 + 头尾 256KB 计算稳定内容哈希，几 GB 4K 原片也能毫秒级生成 clip_id。"""
    h = hashlib.sha256()
    size = path.stat().st_size
    h.update(str(size).encode())
    chunk = 262144
    with path.open("rb") as fh:
        h.update(fh.read(chunk))
        if size > chunk:
            fh.seek(max(0, size - chunk))
            h.update(fh.read(chunk))
    return h.hexdigest()[:10]


def scale_px(base_1080_px: float, target_height: int) -> int:
    """将 1080p 基准像素等比缩放到目标输出高度（至少 1px）。"""
    return max(1, int(round(base_1080_px * (target_height / 1080.0))))


def format_tc(sec: float) -> str:
    sec = max(0.0, sec)
    mins, rem = divmod(sec, 60.0)
    hours, mins = divmod(mins, 60.0)
    return f"{int(hours):02d}:{int(mins):02d}:{rem:05.2f}"


def load_manifest(project_dir: Path) -> dict[str, Any]:
    path = project_dir / "media_manifest.json"
    data = load_json(path)
    if data:
        return data
    return {
        "schema_version": "2.1",
        "project_dir": str(project_dir.resolve()),
        "machine": {"assets": {}, "clips": {}},
        "semantic": {"clips": {}, "rubric_version": "1.0"},
    }


def save_manifest_machine_only(
    project_dir: Path,
    *,
    assets: dict[str, Any] | None = None,
    clips: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """只更新 manifest 的 machine 分区，严格保护 AI 已写入的 semantic 分区不被覆盖。"""
    manifest = load_manifest(project_dir)
    if assets is not None:
        manifest["machine"]["assets"] = assets
    if clips is not None:
        manifest["machine"]["clips"] = clips
    if meta is not None:
        manifest["machine"].update(meta)
    save_json_atomic(project_dir / "media_manifest.json", manifest)
    return manifest
