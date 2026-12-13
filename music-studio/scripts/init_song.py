#!/usr/bin/env python3
"""Initialize a minimal M2~M3 song workspace inside MUSIC_STUDIO_HOME."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Safe song_id: letters/digits/hyphen/underscore, preventing path traversal and cross-OS issues.
SONG_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

# Minimal first-round directories defined in references/design-spec.md Section 7.2.
MINIMAL_SONG_DIRS: tuple[str, ...] = (
    "lyrics",
    "specs",
    "candidates",
    "midi",
    "renders",
)

STATE_TEMPLATES: tuple[str, ...] = (
    "STATUS.md",
    "DECISIONS.md",
    "NEXT.md",
)

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "templates"
DEFAULT_LOCAL_CONFIG = Path.home() / ".config" / "music-studio" / "local.json"


class InitSongError(ValueError):
    """Raised when song initialization violates safety or input contracts."""


def validate_song_id(song_id: str) -> str:
    cleaned = song_id.strip()
    if not SONG_ID_PATTERN.match(cleaned):
        raise InitSongError(
            f"无效的 song_id '{song_id}'：仅允许字母、数字、连字符(-)和下划线(_)，"
            "长度 1~64 且须以字母或数字开头。"
        )
    return cleaned


def resolve_studio_home(
    cli_home: str | None = None,
    *,
    env: dict[str, str] | None = None,
    config_path: Path | None = None,
) -> Path:
    """Resolve MUSIC_STUDIO_HOME with priority: CLI > env > local.json."""
    env_map = os.environ if env is None else env
    cfg_path = DEFAULT_LOCAL_CONFIG if config_path is None else config_path

    if cli_home and cli_home.strip():
        return Path(cli_home.strip()).expanduser().resolve()

    env_home = env_map.get("MUSIC_STUDIO_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()

    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InitSongError(f"无法解析本机配置 {cfg_path}: {exc}") from exc
        home_val = str(raw.get("music_studio_home", "")).strip() if isinstance(raw, dict) else ""
        if home_val:
            return Path(home_val).expanduser().resolve()

    raise InitSongError(
        "未配置私人作品库路径 MUSIC_STUDIO_HOME。"
        f"请传入 --studio-home、设置环境变量 MUSIC_STUDIO_HOME，或在 {cfg_path} 写入 music_studio_home。"
    )


def ensure_not_inside_skill_or_repo(studio_home: Path, *, skill_dir: Path = SKILL_DIR) -> None:
    """Block writing private song artifacts into the public skill or its parent git repository."""
    resolved_home = studio_home.resolve()
    resolved_skill = skill_dir.resolve()

    if _is_same_or_child(resolved_home, resolved_skill) or _is_same_or_child(resolved_skill, resolved_home):
        raise InitSongError(
            f"拒绝写入：作品库路径 ({resolved_home}) 与技能目录 ({resolved_skill}) 重叠。"
            "私人作品必须与公开技能目录严格分离。"
        )

    # Guard against placing private songs inside any git working tree (e.g., agent-grimoire).
    for parent in (resolved_home, *resolved_home.parents):
        if (parent / ".git").exists():
            raise InitSongError(
                f"拒绝写入：作品库路径 ({resolved_home}) 位于 Git 仓库 ({parent}) 内。"
                "请改用独立私人目录或 Google Drive 同步目录。"
            )


def _is_same_or_child(path: Path, ancestor: Path) -> bool:
    try:
        path.relative_to(ancestor)
        return True
    except ValueError:
        return False


def default_device_label() -> str:
    sys_name = platform.system()
    if sys_name == "Darwin":
        return "Mac 主控"
    if sys_name == "Windows":
        return "Windows 主控"
    return f"{sys_name} 主控"


def render_status_md(
    template_text: str,
    *,
    song_id: str,
    timestamp: str,
    device: str,
    has_lyrics: bool,
    test_only: bool,
) -> str:
    stage = "1收词（[TEST-ONLY] 最小闭环验证）" if test_only else "1收词"
    lyrics_rel = "lyrics/original.md" if has_lyrics else "待导入（例：`lyrics/original.md`）"

    replacements = {
        "- **歌曲编号**：待填（例：`song-001`）": f"- **歌曲编号**：`{song_id}`" + (" `[TEST-ONLY]`" if test_only else ""),
        "- **最后更新时间**：待填（例：`2026-12-13 21:00`）": f"- **最后更新时间**：`{timestamp}`",
        "- **当前主编辑设备**：待填（例：`Mac 主控 + Logic Pro` / `Windows 主控`）": f"- **当前主编辑设备**：{device}",
        "- **当前制作阶段**：待填（仅记单曲制作阶段 `1`～`7`：`1收词` / `2出候选` / `3盲听选向` / `4锁基线` / `5整曲编曲` / `6局部改轨` / `7人声与Logic终制`）": f"- **当前制作阶段**：{stage}",
        "- **当前基线版本**：待填（例：`v1`）": "- **当前基线版本**：未锁定",
        "- **上一可回退版本**：待填（例：`无` / `v1`）": "- **上一可回退版本**：无",
        "- **原词相对路径**：待填（例：`lyrics/original.md`）": f"- **原词相对路径**：`{lyrics_rel}`" if has_lyrics else f"- **原词相对路径**：{lyrics_rel}",
        "- **基线 MIDI 相对路径**：待填（例：`midi/v1.mid`）": "- **基线 MIDI 相对路径**：待定（锁定 v1 后由 candidates/ 晋升至 `midi/v1.mid`）",
        "- **基线试听音频相对路径**：待填（例：`renders/v1.wav`）": "- **基线试听音频相对路径**：待定（锁定 v1 后由 candidates/ 晋升至 `renders/v1.wav`）",
        "- **当前锁定契约路径**：待填（例：`specs/locks-v1.yaml`）": "- **当前锁定契约路径**：待定（锁定 v1 后落盘 `specs/locks-v1.yaml`）",
        "- **当前词谱映射路径**：待填（例：`specs/lyric-map-v1.yaml`）": "- **当前词谱映射路径**：待定（生成旋律后落盘 `specs/lyric-map-v1.yaml`）",
        "- **已执行并通过的检查**：待填（须注明证据类型：`Native Audio` / `DSP Analysis` / `MIDI Analysis` / `Visual Analysis` / `Text Only`）": "- **已执行并通过的检查**：无（刚完成脚手架初始化）",
        "- **当前未测项 / 阻塞项**：待填": "- **当前未测项 / 阻塞项**：待生成共享极简伴奏的 A/B 盲听候选与 -18 LUFS 响度校验",
    }
    rendered = template_text
    for old, new in replacements.items():
        rendered = rendered.replace(old, new)
    return rendered


def render_decisions_md(template_text: str, *, has_lyrics: bool, test_only: bool) -> str:
    rendered = template_text
    if has_lyrics:
        rendered = rendered.replace(
            "- **原词锁定**：待填（例：`lyrics/original.md`，严禁未经确认改动）",
            "- **原词锁定**：`lyrics/original.md`（原稿已落盘，严禁未经确认改动）",
        )
    if test_only:
        notice = "\n> **[TEST-ONLY] 声明**：本目录为最小闭环验证用例，严禁记入创作者长期审美偏好或正式作品库。\n"
        rendered = rendered.replace("# DECISIONS.md\n", f"# DECISIONS.md\n{notice}", 1)
    return rendered


def render_next_md(template_text: str, *, has_lyrics: bool) -> str:
    next_action = (
        "基于 `lyrics/original.md` 生成共享极简 3~4 轨伴奏、仅旋律差异化的 A/B 两版短副歌 MIDI、同音色试听 WAV 与 `lyric-map`"
        if has_lyrics
        else "导入创作者原创歌词至 `lyrics/original.md`（或放入哼唱/参考素材），再生成 A/B 候选"
    )
    input_rel = "`lyrics/original.md`" if has_lyrics else "待创作者提供歌词或素材"
    replacements = {
        "- **下一项操作**：待填": f"- **下一项操作**：{next_action}",
        "- **负责方**：待填（`Antigravity 主控` / `Codex 执行端` / `创作者试听` / `Mac Logic Pro`）": "- **负责方**：`Antigravity 主控`",
        "- **输入文件（相对路径）**：待填": f"- **输入文件（相对路径）**：{input_rel}",
        "- **预期输出（相对路径）**：待填": "- **预期输出（相对路径）**：`candidates/A/`、`candidates/B/`、`candidates/blind-map.yaml`",
        "- **验收通过条件**：待填": "- **验收通过条件**：两版均可正常解码、真峰值 ≤ -1 dBTP，且 Integrated LUFS 对齐 -18 LUFS（差值 ≤ 0.5 LU）",
        "- **需要创作者做的唯一决定（如有）**：待填": "- **需要创作者做的唯一决定（如有）**：试听 A/B 后选择偏好的旋律方向",
    }
    rendered = template_text
    for old, new in replacements.items():
        rendered = rendered.replace(old, new)
    return rendered


def init_song(
    song_id: str,
    *,
    studio_home: Path,
    device: str | None = None,
    lyrics_file: Path | None = None,
    test_only: bool = False,
    dry_run: bool = False,
    templates_dir: Path = TEMPLATES_DIR,
    skill_dir: Path = SKILL_DIR,
) -> dict[str, Any]:
    """Create a minimal song workspace without overwriting any existing song."""
    safe_id = validate_song_id(song_id)
    ensure_not_inside_skill_or_repo(studio_home, skill_dir=skill_dir)

    lyrics_content: str | None = None
    if lyrics_file is not None:
        if not lyrics_file.is_file():
            raise InitSongError(f"原词文件不存在: {lyrics_file}")
        lyrics_content = lyrics_file.read_text(encoding="utf-8")

    song_dir = studio_home / "songs" / safe_id
    if song_dir.exists():
        raise InitSongError(
            f"目标歌曲目录已存在，拒绝覆盖: {song_dir}。"
            "如需续做请先按顺序读取 STATUS.md -> DECISIONS.md -> NEXT.md。"
        )

    missing_templates = [name for name in STATE_TEMPLATES if not (templates_dir / name).is_file()]
    if missing_templates:
        raise InitSongError(f"模板目录 {templates_dir} 缺少文件: {', '.join(missing_templates)}")

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    device_label = device.strip() if device and device.strip() else default_device_label()
    has_lyrics = lyrics_content is not None

    planned_dirs = [f"songs/{safe_id}/{sub}" for sub in MINIMAL_SONG_DIRS]
    planned_files = [f"songs/{safe_id}/{name}" for name in STATE_TEMPLATES]
    if has_lyrics:
        planned_files.append(f"songs/{safe_id}/lyrics/original.md")

    if not dry_run:
        for sub in MINIMAL_SONG_DIRS:
            (song_dir / sub).mkdir(parents=True, exist_ok=False)

        status_raw = (templates_dir / "STATUS.md").read_text(encoding="utf-8")
        decisions_raw = (templates_dir / "DECISIONS.md").read_text(encoding="utf-8")
        next_raw = (templates_dir / "NEXT.md").read_text(encoding="utf-8")

        (song_dir / "STATUS.md").write_text(
            render_status_md(
                status_raw,
                song_id=safe_id,
                timestamp=timestamp,
                device=device_label,
                has_lyrics=has_lyrics,
                test_only=test_only,
            ),
            encoding="utf-8",
        )
        (song_dir / "DECISIONS.md").write_text(
            render_decisions_md(decisions_raw, has_lyrics=has_lyrics, test_only=test_only),
            encoding="utf-8",
        )
        (song_dir / "NEXT.md").write_text(
            render_next_md(next_raw, has_lyrics=has_lyrics),
            encoding="utf-8",
        )
        if lyrics_content is not None:
            (song_dir / "lyrics" / "original.md").write_text(lyrics_content, encoding="utf-8")

    return {
        "song_id": safe_id,
        "studio_home": str(studio_home),
        "song_relative_dir": f"songs/{safe_id}",
        "dry_run": dry_run,
        "test_only": test_only,
        "created_dirs": planned_dirs,
        "created_files": planned_files,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="在 MUSIC_STUDIO_HOME 下初始化单曲首轮最小目录（5 目录 + 3 状态文件）。"
    )
    parser.add_argument("song_id", help="单曲目录编号（字母/数字/-/_，如 song-001）")
    parser.add_argument(
        "--studio-home",
        default=None,
        help="私人作品库根目录（覆盖 MUSIC_STUDIO_HOME 与 local.json）",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="记录在 STATUS.md 的当前主编辑设备名称（默认按操作系统推断）",
    )
    parser.add_argument(
        "--lyrics-file",
        default=None,
        help="可选：将指定 UTF-8 原词文件复制到 lyrics/original.md",
    )
    parser.add_argument(
        "--test-only",
        action="store_true",
        help="标记为 [TEST-ONLY] 验证用例，不记入长期审美偏好",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅预览将创建的目录与文件，不写入磁盘",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出结果",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        studio_home = resolve_studio_home(args.studio_home)
        lyrics_path = Path(args.lyrics_file).expanduser().resolve() if args.lyrics_file else None
        result = init_song(
            args.song_id,
            studio_home=studio_home,
            device=args.device,
            lyrics_file=lyrics_path,
            test_only=args.test_only,
            dry_run=args.dry_run,
        )
    except InitSongError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        prefix = "[DRY-RUN] " if result["dry_run"] else ""
        print(f"{prefix}已初始化单曲工作区: {result['song_relative_dir']} (根目录: {result['studio_home']})")
        print("目录:")
        for rel in result["created_dirs"]:
            print(f"  - {rel}")
        print("文件:")
        for rel in result["created_files"]:
            print(f"  - {rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
