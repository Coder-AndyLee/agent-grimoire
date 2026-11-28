#!/usr/bin/env python3
"""打包发布前自动化体检脚本（零外部依赖，兼容扁平合集仓与嵌套 skills/ 单仓）。

检查项：
1. 仓库内禁止存在符号链接（防止逃逸扫描或提交悬空软链）
2. 必备文件（根 README.md、.gitignore；扁平合集仓中每个 Skill 目录须含独立 README.md）与未替换模板占位符（{{...}}）
3. 自包含 Skill 目录结构、SKILL.md frontmatter 规范与命名/长度约束
4. 疑似密钥/Token/数据库连接串/私钥及敏感环境变量文件（区分代码读环境变量，避免误报）
5. 硬编码本机绝对路径、个人邮箱、内网域名/RFC1918 IP 及自定义 --deny-regex
6. Markdown 相对链接越界（禁止逃出仓库根或当前 Skill 目录）与断链（跳过行内代码与围栏代码块）
7. 垃圾缓存目录、大文件、脚本执行权限及脚本环境变量与 README 交叉核对
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

TEXT_EXTENSIONS = {
    ".md", ".txt", ".sh", ".bash", ".zsh", ".ps1", ".py", ".js", ".ts", ".jsx", ".tsx",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".example",
    ".gitignore", ".xml", ".html", ".css", ".sql",
}

FORBIDDEN_DIR_NAMES = {
    ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".tox", ".eggs",
}

RESERVED_TOP_DIRS = {"scripts", "rules", "mcp", "examples", "assets", "docs", "skills"}

JUNK_FILE_NAMES = {".DS_Store", "Thumbs.db"}

SENSITIVE_EXACT_NAMES = {
    ".envrc", ".npmrc", ".netrc", ".pypirc",
    "credentials.json", "service-account.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
}

SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

HIGH_CONF_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/Anthropic/Stripe 风格密钥", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("GitHub Fine-grained Token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("私钥块", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    (
        "数据库连接串含明文密码",
        re.compile(r"\b(?:postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?|amqp)://[^:\s/]+:([^@\s/]{4,})@"),
    ),
    ("硬编码 Bearer Token", re.compile(r"\bBearer\s+([A-Za-z0-9_\-.=]{20,})\b")),
]

SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"([A-Za-z0-9_]*?(?:api_?key|api_?secret|access_?token|auth_?token|secret_?key|private_?key|client_?secret|passw(?:or)?d|passwd|token))"
    r"\s*[:=]\s*(.+)$"
)

SAFE_CODE_VALUE_PREFIXES = (
    "os.environ", "os.getenv", "process.env", "env.", "env[", "system.getenv",
    "config.", "settings.", "args.", "flags.", "self.", "req.", "request.",
    "$", "${", "$(", "<", "{{",
)

PLACEHOLDER_LITERAL_RE = re.compile(
    r"(?i)^(?:your[_-]|replace[_-]|changeme|placeholder|example|dummy|fake[_-]|xxx+|[*._-]+|true|false|null|none|undefined|\s*)$"
)

ABS_PATH_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("macOS 本机绝对路径", re.compile(r"(?<![A-Za-z]:)/Users/[A-Za-z0-9._-]+(?:/[^\s\"'`)\]>]*)?")),
    ("Linux 本机绝对路径", re.compile(r"/(?:home/[A-Za-z0-9._-]+|root)(?:/[^\s\"'`)\]>]*)?")),
    ("Windows 本机绝对路径", re.compile(r"[A-Za-z]:[/\\]Users[/\\][A-Za-z0-9._-]+(?:[/\\][^\s\"'`)\]>]*)?")),
]

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
SAFE_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "users.noreply.github.com"}

PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)
INTRANET_HOST_RE = re.compile(
    r"\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|corp|intranet|lan|local)\b",
    re.IGNORECASE,
)

TEMPLATE_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_ -]{2,64}\}\}")
FENCE_RE = re.compile(r"^([`~]{3,})")
INLINE_CODE_RE = re.compile(r"`[^`]+`")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")

ENV_VAR_USAGE_PATTERNS = [
    re.compile(r"os\.environ\.get\(\s*['\"]([A-Z][A-Z0-9_]{2,})['\"]"),
    re.compile(r"os\.environ\[\s*['\"]([A-Z][A-Z0-9_]{2,})['\"]\s*\]"),
    re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]{2,})['\"]"),
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]{2,})\b"),
]

STANDARD_ENV_VARS = {
    "HOME", "PATH", "PWD", "USER", "USERNAME", "SHELL", "TERM", "TMPDIR", "TEMP", "TMP",
    "CI", "LANG", "LC_ALL", "DEBUG", "NODE_ENV", "PYTHONPATH", "VIRTUAL_ENV",
}


def is_text_file(path: Path) -> bool:
    if path.name in {"README", "LICENSE", "Makefile", "Dockerfile", ".gitignore"}:
        return True
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return True
    try:
        with path.open("rb") as f:
            chunk = f.read(1024)
        return b"\x00" not in chunk
    except OSError:
        return False


def strip_unquoted_comment(val: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(val):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or val[idx - 1].isspace():
                return val[:idx].rstrip()
    return val.strip()


def parse_frontmatter(text: str) -> dict[str, str] | None:
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return None
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx] == "---" or (not lines[idx].startswith((" ", "\t")) and lines[idx].rstrip() == "---"):
            end_idx = idx
            break
    if end_idx is None:
        return None

    data: dict[str, str] = {}
    current_key: str | None = None
    for line in lines[1:end_idx]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")) and ":" in line:
            key, val = line.split(":", 1)
            current_key = key.strip()
            cleaned = strip_unquoted_comment(val.strip())
            if cleaned in {">", ">-", "|", "|-"}:
                data[current_key] = ""
            else:
                if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
                    cleaned = cleaned[1:-1]
                data[current_key] = cleaned
        elif current_key is not None:
            piece = line.strip()
            data[current_key] = (data[current_key] + " " + piece).strip()
    return data


def is_sensitive_filename(fname: str) -> bool:
    if fname == ".env":
        return True
    if fname.startswith(".env.") and not fname.endswith((".example", ".sample", ".template")):
        return True
    if fname in SENSITIVE_EXACT_NAMES:
        return True
    if fname.startswith("id_rsa.") and not fname.endswith(".pub"):
        return True
    if Path(fname).suffix.lower() in SENSITIVE_SUFFIXES:
        return True
    return False


def extract_assigned_secret_literal(raw_rhs: str) -> str | None:
    rhs = raw_rhs.strip().rstrip(",;")
    if not rhs:
        return None
    low = rhs.lower()
    if any(low.startswith(prefix) for prefix in SAFE_CODE_VALUE_PREFIXES):
        return None

    if rhs[0] in {"'", '"'}:
        quote = rhs[0]
        end = rhs.find(quote, 1)
        if end == -1:
            return None
        val = rhs[1:end].strip()
    else:
        token = rhs.split()[0].rstrip(",;")
        if "(" in token or ")" in token or (
            "." in token and not re.match(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$", token)
        ):
            return None
        val = token

    if len(val) < 8:
        return None
    val_low = val.lower()
    if any(val_low.startswith(prefix) for prefix in SAFE_CODE_VALUE_PREFIXES):
        return None
    if PLACEHOLDER_LITERAL_RE.match(val):
        return None
    if "<" in val and ">" in val:
        return None
    if "{{" in val and "}}" in val:
        return None
    return val


def parse_md_link_target(raw: str) -> str:
    target = raw.strip()
    if target.startswith("<") and ">" in target:
        target = target[1:target.index(">")].strip()
    else:
        parts = target.split()
        target = parts[0] if parts else ""
    target = target.split("#", 1)[0].split("?", 1)[0].strip()
    return unquote(target)


def audit_bundle(
    root: Path,
    max_file_mb: float = 5.0,
    public: bool = False,
    deny_regexes: list[str] | None = None,
    items_filter: list[str] | None = None,
    allow_empty: bool = False,
) -> tuple[list[str], list[str], dict[str, int | str]]:
    blockers: list[str] = []
    warnings: list[str] = []
    stats: dict[str, int | str] = {"files": 0, "skills": 0, "layout": "flat"}

    if not root.exists() or not root.is_dir():
        blockers.append(f"目标路径不存在或不是目录: {root}")
        return blockers, warnings, stats

    compiled_deny: list[tuple[str, re.Pattern[str]]] = []
    for raw_re in deny_regexes or []:
        try:
            compiled_deny.append((raw_re, re.compile(raw_re, re.IGNORECASE)))
        except re.error as exc:
            blockers.append(f"无效的 --deny-regex '{raw_re}': {exc}")

    # 1. 根目录必备文件
    readme_path = root / "README.md"
    readme_text = ""
    if not readme_path.is_file() or readme_path.is_symlink():
        blockers.append("缺少仓库根目录实体 README.md（需包含 Clone 后与 Agent 交互及命令行生效说明）")
    else:
        readme_text = readme_path.read_text(encoding="utf-8", errors="ignore")
        if len(readme_text.strip()) < 120:
            warnings.append("根目录 README.md 内容过短，建议补充 Clone 后与 Agent 交互安装、命令安装及生效验证步骤")
        if "git clone" not in readme_text.lower():
            warnings.append("根目录 README.md 未包含 `git clone` 示例，建议补充以便他人快速上手")

    if not (root / ".gitignore").is_file():
        warnings.append("建议在仓库根目录添加 .gitignore，防止后续误提交本地缓存或 .env")

    if not (root / "scripts" / "install.sh").is_file():
        warnings.append("缺少 scripts/install.sh，建议从 skill-packager/assets/install.sh 复制并赋权")

    # 2. 自动识别嵌套布局 (skills/<name>/) 或扁平合集仓布局 (<name>/)
    skills_dir = root / "skills"
    if skills_dir.exists() and (skills_dir.is_dir() or skills_dir.is_symlink()):
        layout = "nested"
        if skills_dir.is_symlink():
            blockers.append("skills/ 目录是符号链接，请展开为实体目录")
            candidate_skill_dirs: list[Path] = []
        else:
            candidate_skill_dirs = sorted(
                p for p in skills_dir.iterdir()
                if not p.name.startswith(".") and (p.is_dir() or p.is_symlink())
            )
    else:
        layout = "flat"
        candidate_skill_dirs = sorted(
            p for p in root.iterdir()
            if not p.name.startswith(".")
            and p.name not in RESERVED_TOP_DIRS
            and p.name not in FORBIDDEN_DIR_NAMES
            and (p.is_dir() or p.is_symlink())
        )
    stats["layout"] = layout

    if items_filter:
        filter_set = set(items_filter)
        found_names = {p.name for p in candidate_skill_dirs}
        for missing in sorted(filter_set - found_names):
            blockers.append(f"--item 指定的 Skill 目录不存在: {missing}")
        candidate_skill_dirs = [p for p in candidate_skill_dirs if p.name in filter_set]

    skill_roots: dict[Path, Path] = {}
    reported_symlink_dirs: set[Path] = set()
    all_readme_texts = [readme_text]

    if not candidate_skill_dirs and not allow_empty:
        if layout == "nested":
            blockers.append("skills/ 目录下未发现任何 Skill 子目录")
        else:
            blockers.append("仓库根目录下未发现任何 Skill / 工作流目录（若为初始空骨架请传 --allow-empty）")

    for sdir in candidate_skill_dirs:
        if sdir.is_symlink():
            blockers.append(f"Skill 目录是符号链接，请用 cp -RL / rsync -aL 展开为实体目录: {sdir.relative_to(root)}")
            reported_symlink_dirs.add(sdir)
            continue
        skill_md = sdir / "SKILL.md"
        if not skill_md.is_file() or skill_md.is_symlink():
            blockers.append(f"Skill 目录缺少实体 SKILL.md: {sdir.relative_to(root)}")
            continue
        if layout == "flat":
            item_readme = sdir / "README.md"
            if not item_readme.is_file() or item_readme.is_symlink():
                blockers.append(f"合集仓子目录缺少专属 README.md: {sdir.relative_to(root)}")
            else:
                item_readme_text = item_readme.read_text(encoding="utf-8", errors="ignore")
                all_readme_texts.append(item_readme_text)
                if len(item_readme_text.strip()) < 80:
                    warnings.append(f"专属 README.md 内容过短: {item_readme.relative_to(root)}")

        stats["skills"] = int(stats["skills"]) + 1
        skill_roots[sdir.resolve()] = sdir.resolve()
        text = skill_md.read_text(encoding="utf-8", errors="ignore")
        fm = parse_frontmatter(text)
        if fm is None:
            blockers.append(f"SKILL.md 缺少合法 YAML frontmatter: {skill_md.relative_to(root)}")
            continue
        name = fm.get("name", "").strip()
        desc = fm.get("description", "").strip()
        if not name:
            blockers.append(f"SKILL.md frontmatter 缺少 name: {skill_md.relative_to(root)}")
        else:
            if name != sdir.name:
                blockers.append(
                    f"Skill 目录名 ({sdir.name}) 与 frontmatter name ({name}) 不一致: {skill_md.relative_to(root)}"
                )
            if not SKILL_NAME_RE.match(name) or len(name) > 64:
                blockers.append(
                    f"Skill name 不符合规范（需小写字母数字连字符且 ≤64 字符）: '{name}' ({skill_md.relative_to(root)})"
                )
        if not desc:
            blockers.append(f"SKILL.md frontmatter 缺少 description: {skill_md.relative_to(root)}")
        elif len(desc) > 1024:
            blockers.append(
                f"SKILL.md description 超过 1024 字符 ({len(desc)} 字符): {skill_md.relative_to(root)}"
            )

    if layout == "nested" and (root / "workflows").exists():
        warnings.append("检测到顶层 workflows/ 目录：请确认所有工作流脚本已自包含在 Skill 目录中，避免 copy 安装后断链")

    # 3. 全仓库遍历（不跟随软链，遇软链一律阻断）
    max_bytes = int(max_file_mb * 1024 * 1024)
    referenced_env_vars: set[str] = set()
    root_resolved = root.resolve()

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        cur_dir = Path(dirpath)
        rel_dir = cur_dir.relative_to(root)
        if ".git" in dirnames:
            dirnames.remove(".git")

        for d in list(dirnames):
            full_d = cur_dir / d
            if full_d.is_symlink():
                if full_d not in reported_symlink_dirs:
                    blockers.append(f"检测到符号链接目录（请展开为实体文件或删除）: {rel_dir / d}")
                dirnames.remove(d)
                continue
            if d in FORBIDDEN_DIR_NAMES:
                blockers.append(f"检测到不应打包的本地缓存/依赖目录: {rel_dir / d}")
                dirnames.remove(d)

        for fname in filenames:
            fpath = cur_dir / fname
            rel_path = fpath.relative_to(root)
            stats["files"] = int(stats["files"]) + 1

            if fpath.is_symlink():
                blockers.append(f"检测到符号链接文件（请展开为实体文件或删除）: {rel_path}")
                continue

            if fname in JUNK_FILE_NAMES:
                warnings.append(f"检测到系统垃圾文件，建议删除: {rel_path}")
                continue

            if is_sensitive_filename(fname):
                blockers.append(f"检测到敏感文件（请删除或改为脱敏 .example 模板）: {rel_path}")
                continue

            try:
                fsize = fpath.stat().st_size
            except OSError:
                continue

            if fsize > max_bytes:
                warnings.append(f"文件体积超过 {max_file_mb:.1f}MB ({fsize / 1024 / 1024:.2f}MB): {rel_path}")

            if not is_text_file(fpath):
                continue

            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            if fpath.suffix == ".sh" and not os.access(fpath, os.X_OK):
                warnings.append(f"Shell 脚本缺少可执行权限 (建议 chmod +x): {rel_path}")
            elif fpath.suffix == ".py" and content.startswith("#!") and not os.access(fpath, os.X_OK):
                warnings.append(f"带 shebang 的 Python 脚本缺少可执行权限 (建议 chmod +x): {rel_path}")

            enclosing_skill_dir: Path | None = None
            fpath_resolved = fpath.resolve()
            for sroot in skill_roots:
                if fpath_resolved.is_relative_to(sroot):
                    enclosing_skill_dir = sroot
                    break

            if fpath.suffix.lower() in {".py", ".js", ".ts", ".jsx", ".tsx"}:
                for env_re in ENV_VAR_USAGE_PATTERNS:
                    for m in env_re.finditer(content):
                        var_name = m.group(1)
                        if var_name not in STANDARD_ENV_VARS:
                            referenced_env_vars.add(var_name)

            lines = content.splitlines()
            fence_char: str | None = None
            fence_len = 0

            for lineno, line in enumerate(lines, start=1):
                stripped = line.strip()
                if fpath.suffix.lower() == ".md":
                    fm_match = FENCE_RE.match(stripped)
                    if fm_match:
                        marker = fm_match.group(1)
                        if fence_char is None:
                            fence_char = marker[0]
                            fence_len = len(marker)
                        elif marker[0] == fence_char and len(marker) >= fence_len and stripped == marker:
                            fence_char = None
                            fence_len = 0

                in_code_block = fence_char is not None

                is_template_doc = "template" in fpath.name.lower() and fpath.name not in {"README.md", "SKILL.md"}
                if fpath.suffix.lower() == ".md" and not is_template_doc:
                    for m in TEMPLATE_PLACEHOLDER_RE.finditer(line):
                        blockers.append(f"发现未替换模板占位符 {m.group(0)}: {rel_path}:{lineno}")

                secret_hit = False
                for label, pattern in HIGH_CONF_SECRET_PATTERNS:
                    m = pattern.search(line)
                    if m:
                        matched = m.group(1) if m.lastindex else m.group(0)
                        if PLACEHOLDER_LITERAL_RE.match(matched) or "<" in matched or "{{" in matched:
                            continue
                        blockers.append(f"疑似泄露 {label}: {rel_path}:{lineno}（已隐藏明文，请核对并脱敏）")
                        secret_hit = True
                        break

                if not secret_hit:
                    am = SECRET_ASSIGN_RE.search(line)
                    if am:
                        literal = extract_assigned_secret_literal(am.group(2))
                        if literal is not None:
                            blockers.append(
                                f"疑似明文凭据赋值 ({am.group(1)}): {rel_path}:{lineno}（已隐藏明文，请核对并脱敏）"
                            )

                for raw_re, pat in compiled_deny:
                    if pat.search(line):
                        blockers.append(f"命中 --deny-regex '{raw_re}': {rel_path}:{lineno}")

                for label, pattern in ABS_PATH_PATTERNS:
                    for m in pattern.finditer(line):
                        hit = m.group(0)
                        if any(tok in hit for tok in ("<", "{{", "YOUR_", "example")):
                            continue
                        warnings.append(f"发现硬编码{label}: {rel_path}:{lineno} -> {hit}")

                target_bucket = blockers if public else warnings
                for em in EMAIL_RE.finditer(line):
                    domain = em.group(1).lower()
                    if domain in SAFE_EMAIL_DOMAINS:
                        continue
                    target_bucket.append(f"发现邮箱地址（请确认是否需脱敏）: {rel_path}:{lineno} -> *@{domain}")
                    break

                if PRIVATE_IP_RE.search(line):
                    target_bucket.append(f"发现 RFC1918 内网 IP: {rel_path}:{lineno}")

                ih = INTRANET_HOST_RE.search(line)
                if ih:
                    target_bucket.append(f"发现疑似内网域名: {rel_path}:{lineno} -> {ih.group(0)}")

                if fpath.suffix.lower() == ".md" and not in_code_block:
                    cleaned_line = INLINE_CODE_RE.sub("", line)
                    for m in MD_LINK_RE.finditer(cleaned_line):
                        raw_target = m.group(1).strip()
                        if not raw_target or raw_target.startswith(
                            ("#", "http://", "https://", "mailto:", "file://", "customization://", "sidecar://")
                        ):
                            continue
                        target_clean = parse_md_link_target(raw_target)
                        if not target_clean or target_clean.startswith(("<", "{{")):
                            continue
                        resolved = (fpath.parent / target_clean).resolve()
                        if not resolved.is_relative_to(root_resolved):
                            blockers.append(f"Markdown 相对链接越界到仓库外部: {rel_path}:{lineno} -> {raw_target}")
                            continue
                        # 允许子目录专属 README 链接回根 README（如 ../README.md），但 SKILL.md 与 Skill 内其他文档严禁越界
                        is_item_readme = (
                            layout == "flat"
                            and enclosing_skill_dir is not None
                            and fpath_resolved == (enclosing_skill_dir / "README.md").resolve()
                            and resolved == readme_path.resolve()
                        )
                        if enclosing_skill_dir is not None and not resolved.is_relative_to(enclosing_skill_dir) and not is_item_readme:
                            blockers.append(
                                f"Skill 内相对链接越界到目录外（copy 安装后会断链）: {rel_path}:{lineno} -> {raw_target}"
                            )
                            continue
                        if not resolved.exists():
                            warnings.append(f"Markdown 相对链接目标不存在: {rel_path}:{lineno} -> {raw_target}")

    combined_readme = "\n".join(all_readme_texts)
    if combined_readme:
        for var_name in sorted(referenced_env_vars):
            if var_name not in combined_readme:
                warnings.append(f"脚本引用了环境变量 `{var_name}`，但 README.md 未说明，建议补充到前置条件")

    return blockers, warnings, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="检查待上传 GitHub 的 Skill/工作流仓库是否规范与脱敏。")
    parser.add_argument("bundle_dir", help="待检查的目标仓库根目录路径")
    parser.add_argument("--max-file-mb", type=float, default=5.0, help="单文件体积告警阈值(MB)，默认 5.0")
    parser.add_argument("--public", action="store_true", help="公开仓库严格模式（将邮箱与内网地址升级为阻断项）")
    parser.add_argument("--allow-empty", action="store_true", help="允许初始空骨架（尚无 Skill 目录）通过检查")
    parser.add_argument(
        "--item",
        action="append",
        default=[],
        help="指定检查某个 Skill 目录名（可重复传入）",
    )
    parser.add_argument(
        "--deny-regex",
        action="append",
        default=[],
        help="自定义敏感正则（可重复传入，例如内网域名特征），命中即阻断",
    )
    args = parser.parse_args()

    root = Path(args.bundle_dir).expanduser().resolve()
    blockers, warnings, stats = audit_bundle(
        root,
        max_file_mb=args.max_file_mb,
        public=args.public,
        deny_regexes=args.deny_regex,
        items_filter=args.item or None,
        allow_empty=args.allow_empty,
    )

    mode_label = "公开严格模式 (--public)" if args.public else "标准模式"
    print(f"=== Skill 打包体检报告 [{mode_label} | 布局: {stats['layout']}]: {root} ===")
    print(f"扫描文件: {stats['files']} 个 | 发现 Skill: {stats['skills']} 个")
    print(f"阻断项: {len(blockers)} | 告警项: {len(warnings)}")

    if blockers:
        print("\n[阻断项 - 必须修复后才可发布]")
        for i, item in enumerate(blockers, start=1):
            print(f"  {i}. {item}")

    if warnings:
        print("\n[告警项 - 请逐项确认]")
        for i, item in enumerate(warnings, start=1):
            print(f"  {i}. {item}")

    if not blockers and not warnings:
        print("\n体检通过：未发现阻断项或告警项。")
    elif not blockers:
        print("\n体检结论：无阻断项，确认上述告警项后即可发布。")

    return 1 if blockers else 0


if __name__ == "__main__":
    sys.exit(main())
