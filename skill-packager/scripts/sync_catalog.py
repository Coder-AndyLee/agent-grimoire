#!/usr/bin/env python3
"""合集仓目录状态识别与根 README 索引表自动维护工具（零外部依赖）。

用法：
  sync_catalog.py check <repo_dir> <item_name>
  sync_catalog.py update-readme <repo_dir>
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

RESERVED_TOP_DIRS = {"scripts", "rules", "mcp", "examples", "assets", "docs", "skills"}
START_MARKER = "<!-- CATALOG:START -->"
END_MARKER = "<!-- CATALOG:END -->"


def parse_frontmatter(text: str) -> dict[str, str]:
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return {}
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx] == "---" or (not lines[idx].startswith((" ", "\t")) and lines[idx].rstrip() == "---"):
            end_idx = idx
            break
    if end_idx is None:
        return {}
    data: dict[str, str] = {}
    current_key: str | None = None
    for line in lines[1:end_idx]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")) and ":" in line:
            key, val = line.split(":", 1)
            current_key = key.strip()
            cleaned = val.strip()
            if cleaned in {">", ">-", "|", "|-"}:
                data[current_key] = ""
            else:
                if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
                    cleaned = cleaned[1:-1]
                data[current_key] = cleaned
        elif current_key is not None:
            data[current_key] = (data[current_key] + " " + line.strip()).strip()
    return data


def discover_items(repo_root: Path) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for entry in sorted(repo_root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in RESERVED_TOP_DIRS:
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            continue
        fm = parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="ignore"))
        name = fm.get("name", entry.name).strip() or entry.name
        desc = fm.get("description", "").strip().replace("|", "\\|").replace("\n", " ")
        if len(desc) > 120:
            desc = desc[:117] + "..."
        has_readme = (entry / "README.md").is_file()
        items.append({
            "dir": entry.name,
            "name": name,
            "description": desc or "（待补充说明）",
            "has_readme": "yes" if has_readme else "no",
        })
    return items


def cmd_check(repo_root: Path, item_name: str) -> int:
    target = repo_root / item_name
    exists = target.is_dir()
    status = "EXISTS" if exists else "NEW"
    items = discover_items(repo_root)
    print(f"STATUS={status}")
    print(f"TARGET_DIR={target}")
    print(f"EXISTING_ITEMS={len(items)}")
    if items:
        print("CATALOG=" + ",".join(i["dir"] for i in items))
    return 0


def build_catalog_markdown(items: list[dict[str, str]]) -> str:
    if not items:
        return (
            "| 名称 | 说明 | 入口文档 |\n"
            "| :--- | :--- | :--- |\n"
            "| _（尚未收录，等待第一卷咒语写入）_ | 使用 `skill-packager` 即可自动新增并登记 | — |"
        )
    lines = [
        "| 名称 | 说明 | 入口文档 |",
        "| :--- | :--- | :--- |",
    ]
    for item in items:
        d = item["dir"]
        link = f"[README](./{d}/README.md) · [SKILL](./{d}/SKILL.md)" if item["has_readme"] == "yes" else f"[SKILL](./{d}/SKILL.md)"
        lines.append(f"| `{d}` | {item['description']} | {link} |")
    return "\n".join(lines)


def cmd_update_readme(repo_root: Path) -> int:
    readme = repo_root / "README.md"
    if not readme.is_file():
        print(f"错误: 未找到根目录 README.md: {readme}", file=sys.stderr)
        return 1
    content = readme.read_text(encoding="utf-8")
    if (content.count(START_MARKER) != 1 or content.count(END_MARKER) != 1
            or content.find(END_MARKER) < content.find(START_MARKER)):
        print(f"错误: {readme} 需要一对顺序正确的 {START_MARKER} / {END_MARKER} 标记", file=sys.stderr)
        return 1
    items = discover_items(repo_root)
    before, rest = content.split(START_MARKER, 1)
    old_table, after = rest.split(END_MARKER, 1)
    # Preserve curated multi-line cells. Keep generating links and plain descriptions.
    curated = {}
    for line in old_table.splitlines():
        match = re.fullmatch(r"\| `([^`]+)` \| (.+) \| \[(?:README|SKILL)\].+ \|", line)
        if match and "<br" in match[2].lower():
            curated[match[1]] = match[2]
    for item in items:
        if item["dir"] in curated:
            item["description"] = curated[item["dir"]]
    table_md = build_catalog_markdown(items)
    updated = f"{before}{START_MARKER}\n{table_md}\n{END_MARKER}{after}"
    if updated != content:
        readme.write_text(updated, encoding="utf-8")
    print(f"已更新 {readme} 目录索引，共收录 {len(items)} 项。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="合集仓状态识别与根目录索引维护")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="检测某 Skill/工作流在合集仓中是否已存在")
    p_check.add_argument("repo_dir", help="本地合集仓根目录")
    p_check.add_argument("item_name", help="目标 Skill/工作流目录名")

    p_upd = sub.add_parser("update-readme", help="按当前目录重新生成根 README.md 索引表")
    p_upd.add_argument("repo_dir", help="本地合集仓根目录")

    args = parser.parse_args()
    repo_root = Path(args.repo_dir).expanduser().resolve()
    if not repo_root.is_dir():
        print(f"错误: 仓库目录不存在: {repo_root}", file=sys.stderr)
        return 1

    if args.cmd == "check":
        return cmd_check(repo_root, args.item_name)
    return cmd_update_readme(repo_root)


if __name__ == "__main__":
    sys.exit(main())
