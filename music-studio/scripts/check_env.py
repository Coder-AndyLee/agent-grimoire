#!/usr/bin/env python3
"""Read-only environment inspector for the music-studio workflow (M1~M4)."""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any

MIN_PYTHON = (3, 10)
DEFAULT_LOCAL_CONFIG = Path.home() / ".config" / "music-studio" / "local.json"

# Match common cloud-sync conflict copy filenames (e.g., "v1 (1).mid", "STATUS (conflict).md").
CONFLICT_COPY_PATTERN = re.compile(r"(\(\d+\)|conflict|冲突)", re.IGNORECASE)

# (import_name, pip_distribution_name, purpose)
# Note: pretty_midi is intentionally excluded to prevent float-second rounding drift in lock checks.
REQUIRED_PYTHON_PACKAGES: tuple[tuple[str, str, str], ...] = (
    ("mido", "mido", "MIDI 原始整数 tick 读写与旋律锁定无损解析（禁用 pretty_midi）"),
    ("numpy", "numpy", "音频波形数组与数值计算"),
    ("scipy", "scipy", "信号滤波与重采样"),
    ("soundfile", "soundfile", "WAV 无损音频读写"),
    ("pyloudnorm", "pyloudnorm", "Integrated LUFS 盲听响度对齐（-18 LUFS / <= 0.5 LU）"),
    ("yaml", "PyYAML", "读写 locks.yaml / lyric-map.yaml / blind-map.yaml 等契约"),
    ("pytest", "pytest", "运行旋律锁定反例回归与脚手架自动化单测"),
)

# (binary_name, stage, required_for_listening, fallback_note)
CLI_TOOLS: tuple[tuple[str, str, bool, str], ...] = (
    ("fluidsynth", "M1~M2 试听硬依赖", True, "缺失时仅允许 --test-synth 跑单测，不可用于人耳盲听"),
    ("ffmpeg", "M2~M5 音视频与真峰值处理", False, "推荐安装，用于真峰值核对与轻量 MP3 导出"),
    ("ffprobe", "音频流信息校验", False, "缺失时可用 soundfile 校验 WAV 采样率/时长/削波"),
    ("codex", "脚本开发 / M4 独立作曲复核", False, "缺失或 Plus 限额时可先单端推进"),
    ("git", "工作流脚本同步", False, "用于同步公开技能仓库"),
)


def resolve_studio_home(
    cli_home: str | None = None,
    *,
    env: dict[str, str] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Resolve MUSIC_STUDIO_HOME with priority: CLI > env > local.json."""
    env_map = os.environ if env is None else env
    cfg_path = DEFAULT_LOCAL_CONFIG if config_path is None else config_path

    if cli_home:
        return _inspect_studio_dir(Path(cli_home).expanduser(), source="cli")

    env_home = env_map.get("MUSIC_STUDIO_HOME", "").strip()
    if env_home:
        return _inspect_studio_dir(Path(env_home).expanduser(), source="env")

    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "configured": False,
                "source": "local_json",
                "config_path": str(cfg_path),
                "path": None,
                "exists": False,
                "song_count": 0,
                "conflict_copies": [],
                "error": f"无法读取本机配置文件: {exc}",
            }
        home_val = str(raw.get("music_studio_home", "")).strip() if isinstance(raw, dict) else ""
        if home_val:
            info = _inspect_studio_dir(Path(home_val).expanduser(), source="local_json")
            info["config_path"] = str(cfg_path)
            return info

    return {
        "configured": False,
        "source": "unset",
        "config_path": str(cfg_path),
        "path": None,
        "exists": False,
        "song_count": 0,
        "conflict_copies": [],
        "error": None,
    }


def resolve_soundfont(
    cli_sf2: str | None = None,
    *,
    env: dict[str, str] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Resolve local GM SoundFont (.sf2) with priority: CLI > MUSIC_STUDIO_SF2 > local.json."""
    env_map = os.environ if env is None else env
    cfg_path = DEFAULT_LOCAL_CONFIG if config_path is None else config_path

    candidate: str | None = None
    source = "unset"
    if cli_sf2 and cli_sf2.strip():
        candidate = cli_sf2.strip()
        source = "cli"
    elif env_map.get("MUSIC_STUDIO_SF2", "").strip():
        candidate = env_map["MUSIC_STUDIO_SF2"].strip()
        source = "env"
    elif cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            val = str(raw.get("soundfont_path", "")).strip() if isinstance(raw, dict) else ""
            if val:
                candidate = val
                source = "local_json"
        except (OSError, json.JSONDecodeError):
            pass

    if not candidate:
        return {"configured": False, "source": "unset", "path": None, "exists": False}

    sf2_path = Path(candidate).expanduser()
    return {
        "configured": True,
        "source": source,
        "path": str(sf2_path),
        "exists": sf2_path.is_file(),
    }


def scan_conflict_copies(root: Path, *, limit: int = 20) -> list[str]:
    """Scan studio directory for cloud-sync conflict copies (e.g. 'v1 (1).mid')."""
    if not root.is_dir():
        return []
    hits: list[str] = []
    for entry in sorted(root.rglob("*")):
        if entry.is_file() and CONFLICT_COPY_PATTERN.search(entry.name):
            try:
                hits.append(entry.relative_to(root).as_posix())
            except ValueError:
                hits.append(entry.name)
            if len(hits) >= limit:
                break
    return hits


def _inspect_studio_dir(path: Path, *, source: str) -> dict[str, Any]:
    exists = path.is_dir()
    songs_dir = path / "songs"
    song_count = 0
    if songs_dir.is_dir():
        song_count = sum(1 for entry in songs_dir.iterdir() if entry.is_dir())
    conflicts = scan_conflict_copies(path) if exists else []
    return {
        "configured": True,
        "source": source,
        "path": str(path),
        "exists": exists,
        "songs_dir_exists": songs_dir.is_dir(),
        "song_count": song_count,
        "conflict_copies": conflicts,
        "error": None,
    }


def check_python_packages() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for import_name, dist_name, purpose in REQUIRED_PYTHON_PACKAGES:
        spec = importlib.util.find_spec(import_name)
        installed = spec is not None
        version: str | None = None
        if installed:
            try:
                version = importlib.metadata.version(dist_name)
            except importlib.metadata.PackageNotFoundError:
                version = "unknown"
        results.append(
            {
                "import_name": import_name,
                "package": dist_name,
                "installed": installed,
                "version": version,
                "purpose": purpose,
            }
        )
    return results


def check_cli_tools() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for binary, stage, required_for_listening, fallback_note in CLI_TOOLS:
        located = shutil.which(binary)
        results.append(
            {
                "name": binary,
                "installed": located is not None,
                "path": located,
                "stage": stage,
                "required_for_listening": required_for_listening,
                "fallback": fallback_note,
            }
        )
    return results


def collect_report(
    cli_home: str | None = None,
    *,
    cli_sf2: str | None = None,
    env: dict[str, str] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    py_ver = sys.version_info[:3]
    py_ok = py_ver >= MIN_PYTHON
    packages = check_python_packages()
    tools = check_cli_tools()
    studio_home = resolve_studio_home(cli_home, env=env, config_path=config_path)
    soundfont = resolve_soundfont(cli_sf2, env=env, config_path=config_path)

    missing_packages = [pkg["package"] for pkg in packages if not pkg["installed"]]
    fluidsynth_ok = any(t["name"] == "fluidsynth" and t["installed"] for t in tools)
    listening_ready = bool(fluidsynth_ok and soundfont["exists"])
    conflict_count = len(studio_home.get("conflict_copies", []))

    m1_m3_ready = (
        py_ok
        and not missing_packages
        and listening_ready
        and studio_home.get("error") is None
        and conflict_count == 0
    )

    return {
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "python_executable": sys.executable,
            "python_version": ".".join(str(v) for v in py_ver),
            "python_ok": py_ok,
            "min_python": ".".join(str(v) for v in MIN_PYTHON),
        },
        "required_python_packages": packages,
        "cli_tools": tools,
        "soundfont": soundfont,
        "studio_home": studio_home,
        "summary": {
            "status": "READY_M1_M3" if m1_m3_ready else "BLOCKED_M1_M3",
            "missing_required_packages": missing_packages,
            "listening_ready": listening_ready,
            "studio_home_ready": bool(studio_home["configured"] and studio_home["exists"]),
            "conflict_copy_count": conflict_count,
        },
    }


def format_text_report(report: dict[str, Any]) -> str:
    plat = report["platform"]
    summary = report["summary"]
    studio = report["studio_home"]
    sf2 = report["soundfont"]

    lines = [
        "=== Music Studio 本机环境体检（只读） ===",
        f"系统平台   : {plat['system']} {plat['release']}",
        f"Python     : {plat['python_version']} ({plat['python_executable']}) "
        f"[{'OK' if plat['python_ok'] else 'TOO_OLD'}]",
        "",
        "--- 1. M1~M3 核心 Python 依赖（校验器禁用 pretty_midi） ---",
    ]
    for pkg in report["required_python_packages"]:
        mark = "OK  " if pkg["installed"] else "MISS"
        ver = pkg["version"] or "-"
        lines.append(f"  [{mark}] {pkg['package']:<12} ({ver:<10})  {pkg['purpose']}")

    lines.append("")
    lines.append("--- 2. 音频渲染与外部工具 ---")
    for tool in report["cli_tools"]:
        if tool["installed"]:
            mark = "OK  "
        else:
            mark = "MISS" if tool["required_for_listening"] else "OPT "
        detail = tool["path"] if tool["installed"] else tool["fallback"]
        lines.append(f"  [{mark}] {tool['name']:<12} ({tool['stage']}) -> {detail}")

    sf2_mark = "OK  " if sf2["exists"] else "MISS"
    sf2_detail = (
        f"{sf2['path']} (来源: {sf2['source']})"
        if sf2["configured"]
        else "未设置 MUSIC_STUDIO_SF2（请指向本机免费 GM .sf2 音色库，不入仓不入云）"
    )
    lines.append(f"  [{sf2_mark}] SoundFont    (M1~M2 试听硬依赖) -> {sf2_detail}")

    lines.append("")
    lines.append("--- 3. 私人作品库路径（MUSIC_STUDIO_HOME）与同步冲突检查 ---")
    if studio["error"]:
        lines.append(f"  [ERR ] 配置异常: {studio['error']}")
    elif not studio["configured"]:
        lines.append(
            f"  [UNSET] 尚未配置 MUSIC_STUDIO_HOME 或 {studio['config_path']}；"
            "建议 Google Drive 设为离线可用/镜像模式，或先用本地沙盒目录开发。"
        )
    else:
        exists_flag = "目录存在" if studio["exists"] else "目录尚未创建"
        lines.append(
            f"  [{'OK  ' if studio['exists'] else 'WARN'}] {studio['path']} "
            f"(来源: {studio['source']} | {exists_flag} | 已有歌曲: {studio['song_count']})"
        )
        if studio["conflict_copies"]:
            lines.append(
                f"  [WARN] 发现 {len(studio['conflict_copies'])} 个疑似云盘同步冲突副本（请确认云盘已设离线镜像模式并人工清理）："
            )
            for rel in studio["conflict_copies"]:
                lines.append(f"         - {rel}")

    lines.append("")
    lines.append(f"体检结论: {summary['status']}")
    if summary["missing_required_packages"]:
        missing_str = " ".join(summary["missing_required_packages"])
        lines.append(f"建议安装缺失 Python 依赖: python -m pip install {missing_str}")
    if not summary["listening_ready"]:
        lines.append("试听渲染未就绪: 请确认已安装 fluidsynth 并设置 MUSIC_STUDIO_SF2 指向本地 .sf2 音色库")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="只读体检 Music Studio 本机 Python 音乐库、FluidSynth/SoundFont、外部工具与作品库冲突副本。"
    )
    parser.add_argument(
        "--studio-home",
        default=None,
        help="临时指定私人作品库根目录 MUSIC_STUDIO_HOME（优先级高于环境变量与 local.json）",
    )
    parser.add_argument(
        "--soundfont",
        default=None,
        help="临时指定本机免费 GM SoundFont (.sf2) 路径（优先级高于 MUSIC_STUDIO_SF2）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出体检结果",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="若 M1~M3 核心依赖、试听音色库缺失或存在冲突副本/配置错误，则返回非零退出码 1",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = collect_report(args.studio_home, cli_sf2=args.soundfont)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report))

    if report["studio_home"].get("error"):
        return 1
    if args.strict and report["summary"]["status"] != "READY_M1_M3":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
