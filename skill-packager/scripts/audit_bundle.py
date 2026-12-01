#!/usr/bin/env python3
"""打包发布前严格隐私与合规自动化审核脚本（零外部依赖，兼容扁平合集仓与嵌套 skills/ 单仓）。

默认严格拦截个人与公司隐私内容（均视为阻断项）：
1. 符号链接（防止逃逸扫描或提交悬空软链）
2. 必备文件（根 README.md、.gitignore；扁平合集仓子目录专属 README.md）与未替换 {{...}} 占位符
3. 自包含 Skill 目录结构、SKILL.md frontmatter 规范与命名/长度约束
4. 密钥 / Token / JWT / 通用 Webhook / 数据库与 URL 明文凭据 / 私钥 / Cookie-Session 及敏感文件（放行环境变量读取代码）
5. 个人与公司隐私：本机绝对路径、个人/公司邮箱、手机号、RFC1918 内网 IP、内网域名、
   文件/目录路径名敏感词，以及自动载入 ~/.config/skill-packager/config.json 的 deny_regexes 与本机用户名/全局 Git 邮箱特征
6. Markdown 相对链接越界（禁止逃出仓库根或当前 Skill 目录）与断链（跳过行内代码与围栏代码块）
7. 检测未清空单元格输出的 .ipynb 文件，并输出外部域名清单与非文本/二进制文件清单供人工终审
8. 目标为 Git 仓库时默认启用局部提交身份核验与待推送历史提交（diff、commit message、author/committer、remote URL）扫描
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

TEXT_EXTENSIONS = {
    ".md", ".txt", ".sh", ".bash", ".zsh", ".ps1", ".py", ".js", ".ts", ".jsx", ".tsx",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".example",
    ".gitignore", ".xml", ".html", ".css", ".sql",
    ".ipynb", ".csv", ".tsv", ".conf", ".properties", ".tf", ".tfvars",
    ".graphql", ".proto", ".go", ".rs", ".java", ".rb", ".php", ".swift", ".kt",
    ".c", ".h", ".cpp", ".hpp",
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

GENERIC_OS_USERNAMES = {
    "user", "root", "admin", "runner", "ubuntu", "coder", "developer", "guest", "mac", "apple",
}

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
    (
        "硬编码 Cookie/Session 凭据",
        re.compile(r"(?i)\b(?:cookie|set-cookie)\s*:\s*[^\n]*(?:session|token|auth|sid|jwt)[^;\n]{8,}"),
    ),
    ("JWT Token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "通用 Webhook URL 凭据",
        re.compile(
            r"https?://[^/\s\"'`<>)\]]+/[^\s\"'`<>)\]]*(?:webhook|bot/v\d+/hook)[^\s\"'`<>)\]]*"
            r"(?:/[A-Za-z0-9_-]{12,}|[?&](?:key|token|access_token)=[A-Za-z0-9_-]{12,})",
            re.IGNORECASE,
        ),
    ),
    ("URL 内嵌明文凭据", re.compile(r"\bhttps?://[^:\s/]+:([^@\s/]{4,})@[A-Za-z0-9.-]+")),
    (
        "URL 参数明文密钥",
        re.compile(
            r"(?i)[?&](?:access_token|api_key|apikey|client_secret|secret_key|private_key|auth_token)=([A-Za-z0-9_\-.]{16,})"
        ),
    ),
]

SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"([A-Za-z0-9_]*?(?:api_?key|api_?secret|access_?token|auth_?token|secret_?key|private_?key|client_?secret|passw(?:or)?d|passwd|token|cookie|session_?id))"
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

# 中国大陆 11 位手机号（避开长数字串/时间戳）
CN_PHONE_RE = re.compile(r"(?<![0-9A-Za-z_])(?:\+?86[-\s]?)?(1[3-9]\d{9})(?![0-9A-Za-z_])")

# 外部 URL 域名提取（用于生成上传前外部域名终审清单）
URL_HOST_RE = re.compile(r"https?://([^/\s\"'`<>)\]]+)", re.IGNORECASE)
IGNORED_INVENTORY_HOSTS = {
    "localhost", "127.0.0.1", "0.0.0.0", "example.com", "example.org", "example.net",
}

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


def run_git(args: list[str], cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except OSError:
        return ""


def load_local_privacy_context(config_path: Path | None) -> tuple[dict, list[tuple[str, str]]]:
    """加载本机配置与当前机器的隐私特征（返回 config 字典与 (来源描述, 正则) 列表）。"""
    cfg: dict = {}
    auto_denies: list[tuple[str, str]] = []
    seen_patterns: set[str] = set()

    def add_deny(source: str, pattern: str) -> None:
        if pattern and pattern not in seen_patterns:
            seen_patterns.add(pattern)
            auto_denies.append((source, pattern))

    if config_path and config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cfg = {}

    profile = cfg.get("profile", {}) if isinstance(cfg, dict) else {}
    default_repo = cfg.get("default_repo", {}) if isinstance(cfg, dict) else {}

    for raw in list(profile.get("deny_regexes", []) or []) + list(default_repo.get("deny_regexes", []) or []):
        if isinstance(raw, str) and raw.strip():
            add_deny("本机配置 deny_regexes", raw.strip())

    # 从本机 profile.git_user_email 提取个人邮箱（禁止出现在仓库文件内容中）
    personal_email = str(profile.get("git_user_email", "") or "").strip()
    if "@" in personal_email:
        add_deny("本机个人邮箱", re.escape(personal_email))
        local_part = personal_email.split("@", 1)[0]
        if len(local_part) >= 5 and local_part.lower() != str(profile.get("owner", "")).lower():
            add_deny("本机个人邮箱前缀", rf"\b{re.escape(local_part)}\b")

    # 从全局 git config 提取可能属于公司的姓名/邮箱与域名
    global_email = run_git(["config", "--global", "user.email"])
    if "@" in global_email:
        add_deny("全局 Git 邮箱", re.escape(global_email))
        g_local, g_domain = global_email.split("@", 1)
        if g_domain.lower() not in SAFE_EMAIL_DOMAINS:
            add_deny("全局 Git 邮箱域名", re.escape(g_domain))
        if len(g_local) >= 5:
            add_deny("全局 Git 邮箱前缀", re.escape(g_local))

    global_name = run_git(["config", "--global", "user.name"])
    owner = str(profile.get("owner", "") or "").strip()
    if global_name and len(global_name) >= 5 and global_name.lower() != owner.lower():
        add_deny("全局 Git 用户名", re.escape(global_name))

    # 本机 OS 用户名（过滤过于泛化的用户名）
    try:
        os_user = getpass.getuser().strip()
    except Exception:
        os_user = os.environ.get("USER", "").strip()
    if len(os_user) >= 4 and os_user.lower() not in GENERIC_OS_USERNAMES and os_user.lower() != owner.lower():
        add_deny("本机系统用户名", rf"\b{re.escape(os_user)}\b")

    return cfg, auto_denies


def extract_external_hosts(line: str) -> list[str]:
    """提取文本行中的外部 URL 主机名（过滤占位符与标准示例域名）。"""
    hosts: list[str] = []
    for m in URL_HOST_RE.finditer(line):
        raw_host = m.group(1).strip().rstrip(".,;:!?")
        if not raw_host:
            continue
        if "@" in raw_host:
            raw_host = raw_host.rsplit("@", 1)[1]
        if ":" in raw_host and not raw_host.startswith("["):
            raw_host = raw_host.split(":", 1)[0]
        host = raw_host.lower().strip(".")
        if not host or "." not in host:
            continue
        if any(ch in host for ch in ("<", ">", "{", "}", "$", "*", "\\", "[", "]")):
            continue
        if host in IGNORED_INVENTORY_HOSTS or host.endswith((".example.com", ".example.org", ".example.net")):
            continue
        hosts.append(host)
    return hosts


def scan_sensitive_line(
    line: str,
    location: str,
    compiled_deny: list[tuple[str, str, re.Pattern[str]]],
) -> list[str]:
    """统一执行单行脱敏扫描（供工作区文本文件与待推送 Git 历史共用）。"""
    hits: list[str] = []

    secret_hit = False
    for label, pattern in HIGH_CONF_SECRET_PATTERNS:
        m = pattern.search(line)
        if m:
            matched = m.group(1) if m.lastindex else m.group(0)
            if PLACEHOLDER_LITERAL_RE.match(matched) or "<" in matched or "{{" in matched:
                continue
            hits.append(f"疑似泄露 {label}: {location}（已隐藏明文，请核对并脱敏）")
            secret_hit = True
            break

    if not secret_hit:
        am = SECRET_ASSIGN_RE.search(line)
        if am:
            literal = extract_assigned_secret_literal(am.group(2))
            if literal is not None:
                hits.append(
                    f"疑似明文凭据赋值 ({am.group(1)}): {location}（已隐藏明文，请核对并脱敏）"
                )

    for source, _raw_re, pat in compiled_deny:
        if pat.search(line):
            hits.append(f"命中隐私/公司信息拦截 [{source}]: {location}（已隐藏明文，请清除）")
            break

    for label, pattern in ABS_PATH_PATTERNS:
        for m in pattern.finditer(line):
            hit = m.group(0)
            if any(tok in hit for tok in ("<", "{{", "YOUR_", "example")):
                continue
            hits.append(f"发现硬编码{label}（严禁上传本机路径）: {location} -> {hit}")

    for em in EMAIL_RE.finditer(line):
        domain = em.group(1).lower()
        if domain in SAFE_EMAIL_DOMAINS:
            continue
        hits.append(f"发现个人/公司邮箱（严禁上传）: {location} -> *@{domain}")
        break

    if CN_PHONE_RE.search(line):
        hits.append(f"疑似发现个人手机号（严禁上传）: {location}（已隐藏明文）")

    if PRIVATE_IP_RE.search(line):
        hits.append(f"发现 RFC1918 内网 IP（严禁上传）: {location}")

    ih = INTRANET_HOST_RE.search(line)
    if ih:
        hits.append(f"发现内网域名（严禁上传）: {location} -> {ih.group(0)}")

    return hits


def _is_disallowed_identity(email: str, name: str, cfg: dict, global_email: str) -> str | None:
    profile = cfg.get("profile", {}) if isinstance(cfg, dict) else {}
    expected_email = str(profile.get("git_user_email", "") or "").strip()

    if global_email and global_email != expected_email:
        g_domain = global_email.split("@", 1)[1].lower() if "@" in global_email else ""
        e_domain = email.split("@", 1)[1].lower() if "@" in email else ""
        if email == global_email or (g_domain and g_domain not in SAFE_EMAIL_DOMAINS and e_domain == g_domain):
            return "疑似使用全局公司邮箱或公司域名"

    if expected_email and email == expected_email:
        return None

    for raw in list(profile.get("deny_regexes", []) or []):
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            if re.search(raw, email, re.IGNORECASE) or re.search(raw, name, re.IGNORECASE):
                return f"命中禁止正则 '{raw}'"
        except re.error:
            pass
    return None


def check_git_identity(root: Path, cfg: dict) -> list[str]:
    """核验目标 Git 仓库已显式设置局部个人身份，防止落回全局公司邮箱。"""
    issues: list[str] = []
    if not (root / ".git").exists():
        return issues

    local_name = run_git(["config", "--local", "user.name"], cwd=root)
    local_email = run_git(["config", "--local", "user.email"], cwd=root)
    global_email = run_git(["config", "--global", "user.email"])

    profile = cfg.get("profile", {}) if isinstance(cfg, dict) else {}
    expected_name = str(profile.get("git_user_name", "") or "").strip()
    expected_email = str(profile.get("git_user_email", "") or "").strip()

    if not local_name or not local_email:
        issues.append("Git 仓库未设置局部 user.name / user.email（可能落回全局公司邮箱），请用 git config --local 配置个人身份")
        return issues

    if expected_name and local_name != expected_name:
        issues.append(f"Git 局部 user.name ({local_name}) 与本机配置 ({expected_name}) 不一致")
    if expected_email and local_email != expected_email:
        issues.append(f"Git 局部 user.email ({local_email}) 与本机配置 ({expected_email}) 不一致")

    reason = _is_disallowed_identity(local_email, local_name, cfg, global_email)
    if reason:
        issues.append(f"Git 局部提交身份异常（{reason}），严禁使用公司或受限身份提交")

    return issues


def check_git_history(
    root: Path,
    cfg: dict,
    compiled_deny: list[tuple[str, str, re.Pattern[str]]],
    max_commits: int = 200,
) -> tuple[list[str], list[str], int]:
    """扫描待推送 Git 历史提交（author/committer 邮箱、commit message、diff 新增行）与 remote URL。"""
    blockers: list[str] = []
    warnings: list[str] = []
    if not (root / ".git").exists():
        return blockers, warnings, 0

    remotes = run_git(["remote", "-v"], cwd=root)
    for rline in remotes.splitlines():
        if re.search(r"https?://[^:\s/]+:[^@\s/]+@", rline) or re.search(r"\b(?:ghp|gho|github_pat)_[A-Za-z0-9_]+", rline):
            blockers.append("git remote URL 中疑似包含明文 Token 或密码，请清除后再推送")
            break

    if not run_git(["rev-parse", "--verify", "HEAD"], cwd=root):
        return blockers, warnings, 0

    upstream = run_git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=root)
    rev_spec = f"{upstream}..HEAD" if upstream else "HEAD"
    rev_output = run_git(["rev-list", f"--max-count={max_commits + 1}", rev_spec], cwd=root)
    commits = [c.strip() for c in rev_output.splitlines() if c.strip()]
    if len(commits) > max_commits:
        warnings.append(f"待推送历史提交超过 {max_commits} 条，仅自动扫描最近 {max_commits} 条，请人工抽检更早提交")
        commits = commits[:max_commits]

    if not commits:
        return blockers, warnings, 0

    global_email = run_git(["config", "--global", "user.email"])
    for sha in commits:
        short_sha = sha[:8]
        meta = run_git(["show", "-s", "--format=%an%x1f%ae%x1f%cn%x1f%ce%x1f%B", sha], cwd=root)
        parts = meta.split("\x1f", 4)
        if len(parts) == 5:
            an, ae, cn, ce, msg = parts
            for role, name, email in (("author", an, ae), ("committer", cn, ce)):
                reason = _is_disallowed_identity(email, name, cfg, global_email)
                if reason:
                    blockers.append(
                        f"待推送 Git 历史提交 {short_sha} 的 {role} 身份异常（{reason}），请重写历史后再推送"
                    )
            for idx, mline in enumerate(msg.splitlines(), start=1):
                if mline.strip():
                    blockers.extend(
                        scan_sensitive_line(mline, f"git-commit:{short_sha}(message:{idx})", compiled_deny)
                    )

        patch = run_git(["show", "--format=", "--unified=0", "--no-color", sha], cwd=root)
        cur_file = "<unknown>"
        diff_hits_for_commit = 0
        for pline in patch.splitlines():
            if pline.startswith("+++ b/"):
                cur_file = pline[6:]
                continue
            if pline.startswith("+") and not pline.startswith("+++"):
                added = pline[1:]
                line_hits = scan_sensitive_line(added, f"git-history:{short_sha}:{cur_file}", compiled_deny)
                if line_hits:
                    blockers.extend(line_hits)
                    diff_hits_for_commit += len(line_hits)
                    if diff_hits_for_commit >= 20:
                        blockers.append(
                            f"待推送 Git 历史提交 {short_sha} 敏感命中过多（已截断），请彻底清理历史后再推送"
                        )
                        break

    return blockers, warnings, len(commits)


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
    if val.startswith("[") and "]" in val:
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
    config_path: Path | None = None,
    use_local_config: bool = True,
    check_git: bool = False,
    check_history: bool = False,
) -> tuple[list[str], list[str], dict[str, object]]:
    blockers: list[str] = []
    warnings: list[str] = []
    stats: dict[str, object] = {
        "files": 0,
        "skills": 0,
        "layout": "flat",
        "privacy_rules": 0,
        "history_commits": 0,
        "external_domains": [],
        "binary_files": [],
    }

    if not root.exists() or not root.is_dir():
        blockers.append(f"目标路径不存在或不是目录: {root}")
        return blockers, warnings, stats

    cfg: dict = {}
    all_deny_specs: list[tuple[str, str]] = []
    if use_local_config:
        cfg, auto_denies = load_local_privacy_context(config_path)
        all_deny_specs.extend(auto_denies)

    seen_raw = {pat for _, pat in all_deny_specs}
    for raw_re in deny_regexes or []:
        if raw_re not in seen_raw:
            seen_raw.add(raw_re)
            all_deny_specs.append(("命令行 --deny-regex", raw_re))

    compiled_deny: list[tuple[str, str, re.Pattern[str]]] = []
    for source, raw_re in all_deny_specs:
        try:
            compiled_deny.append((source, raw_re, re.compile(raw_re, re.IGNORECASE)))
        except re.error as exc:
            blockers.append(f"无效的禁止正则 '{raw_re}' ({source}): {exc}")
    stats["privacy_rules"] = len(compiled_deny)

    has_custom_deny = any(
        src in {"本机配置 deny_regexes", "命令行 --deny-regex"} for src, _, _ in compiled_deny
    )
    if use_local_config and not has_custom_deny:
        warnings.append(
            "未检测到自定义公司/个人屏蔽词（config.json deny_regexes 或 --deny-regex），建议补充公司名、内部域名或姓名特征以防漏检"
        )

    if check_git:
        blockers.extend(check_git_identity(root, cfg))

    if check_history:
        hist_blockers, hist_warnings, scanned_commits = check_git_history(root, cfg, compiled_deny)
        blockers.extend(hist_blockers)
        warnings.extend(hist_warnings)
        stats["history_commits"] = scanned_commits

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

    all_discovered_skill_dirs = list(candidate_skill_dirs)
    if items_filter:
        filter_set = set(items_filter)
        found_names = {p.name for p in candidate_skill_dirs}
        for missing in sorted(filter_set - found_names):
            blockers.append(f"--item 指定的 Skill 目录不存在: {missing}")
        candidate_skill_dirs = [p for p in candidate_skill_dirs if p.name in filter_set]

    skill_roots: dict[Path, Path] = {}
    reported_symlink_dirs: set[Path] = set()
    all_readme_texts = [readme_text]
    for d in all_discovered_skill_dirs:
        if not d.is_symlink():
            r = d / "README.md"
            if r.is_file() and not r.is_symlink():
                all_readme_texts.append(r.read_text(encoding="utf-8", errors="ignore"))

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

    # 3. 全仓库遍历（不跟随软链，个人/公司隐私默认全部阻断）
    max_bytes = int(max_file_mb * 1024 * 1024)
    referenced_env_vars: set[str] = set()
    external_domains: set[str] = set()
    binary_files: list[str] = []
    root_resolved = root.resolve()

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        cur_dir = Path(dirpath)
        rel_dir = cur_dir.relative_to(root)
        if ".git" in dirnames:
            dirnames.remove(".git")

        for d in list(dirnames):
            full_d = cur_dir / d
            rel_d_str = str((rel_dir / d) if str(rel_dir) != "." else Path(d))
            for source, _raw_re, pat in compiled_deny:
                if pat.search(rel_d_str):
                    blockers.append(f"目录名命中隐私/公司信息拦截 [{source}]: {rel_d_str}")
                    break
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
            rel_path_str = str(rel_path)
            stats["files"] = int(stats["files"]) + 1

            for source, _raw_re, pat in compiled_deny:
                if pat.search(rel_path_str):
                    blockers.append(f"文件名命中隐私/公司信息拦截 [{source}]: {rel_path_str}")
                    break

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
                binary_files.append(rel_path_str)
                continue

            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            if fpath.suffix == ".sh" and not os.access(fpath, os.X_OK):
                warnings.append(f"Shell 脚本缺少可执行权限 (建议 chmod +x): {rel_path}")
            elif fpath.suffix == ".py" and content.startswith("#!") and not os.access(fpath, os.X_OK):
                warnings.append(f"带 shebang 的 Python 脚本缺少可执行权限 (建议 chmod +x): {rel_path}")
            elif fpath.suffix.lower() == ".ipynb":
                try:
                    nb_data = json.loads(content)
                    cells = nb_data.get("cells", []) if isinstance(nb_data, dict) else []
                    if any(isinstance(c, dict) and c.get("outputs") for c in cells):
                        warnings.append(f"Notebook 含未清空的单元格输出（可能残留运行结果/环境信息，建议清空）: {rel_path}")
                except json.JSONDecodeError:
                    pass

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

                blockers.extend(scan_sensitive_line(line, f"{rel_path}:{lineno}", compiled_deny))
                for host in extract_external_hosts(line):
                    external_domains.add(host)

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

    if binary_files:
        warnings.append(
            f"检测到 {len(binary_files)} 个非文本/二进制文件（无法正则扫描），上传前请人工逐个核验截图画面与元数据"
        )

    stats["external_domains"] = sorted(external_domains)
    stats["binary_files"] = sorted(binary_files)

    return blockers, warnings, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="上传 GitHub 前严格隐私与合规审核脚本。")
    parser.add_argument("bundle_dir", help="待检查的目标仓库根目录路径")
    parser.add_argument("--max-file-mb", type=float, default=5.0, help="单文件体积告警阈值(MB)，默认 5.0")
    parser.add_argument("--public", action="store_true", help="公开仓库标记（所有隐私项默认已按最高严格度阻断）")
    parser.add_argument("--allow-empty", action="store_true", help="允许初始空骨架（尚无 Skill 目录）通过检查")
    parser.add_argument("--check-git", action="store_true", help="核验 Git 局部提交身份（目标含 .git 时默认自动启用）")
    parser.add_argument(
        "--check-history",
        action="store_true",
        help="扫描待推送 Git 历史提交与 remote URL（目标含 .git 时默认自动启用）",
    )
    parser.add_argument("--skip-git", action="store_true", help="跳过 Git 身份与历史提交检查（仅用于隔离测试）")
    parser.add_argument(
        "--config",
        default=str(Path.home() / ".config" / "skill-packager" / "config.json"),
        help="本机隐私配置文件路径（默认 ~/.config/skill-packager/config.json）",
    )
    parser.add_argument("--no-local-config", action="store_true", help="跳过自动读取本机配置与全局 Git/OS 隐私特征（仅用于隔离测试）")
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
        help="自定义敏感正则（可重复传入），命中即阻断",
    )
    args = parser.parse_args()

    root = Path(args.bundle_dir).expanduser().resolve()
    is_git_repo = (root / ".git").exists()
    do_check_git = False if args.skip_git else (args.check_git or is_git_repo)
    do_check_history = False if args.skip_git else (args.check_history or is_git_repo)

    cfg_path = None if args.no_local_config else Path(args.config).expanduser()
    blockers, warnings, stats = audit_bundle(
        root,
        max_file_mb=args.max_file_mb,
        public=args.public,
        deny_regexes=args.deny_regex,
        items_filter=args.item or None,
        allow_empty=args.allow_empty,
        config_path=cfg_path,
        use_local_config=not args.no_local_config,
        check_git=do_check_git,
        check_history=do_check_history,
    )

    mode_parts = ["严格隐私审核模式"]
    if do_check_git:
        mode_parts.append("Git身份核验")
    if do_check_history:
        mode_parts.append("待推送历史扫描")
    mode_label = " + ".join(mode_parts)

    ext_domains = stats.get("external_domains", [])
    bin_files = stats.get("binary_files", [])
    hist_commits = int(stats.get("history_commits", 0))

    print(f"=== Skill 上传前审核报告 [{mode_label} | 布局: {stats['layout']}]: {root} ===")
    print(
        f"扫描文件: {stats['files']} 个 | 发现 Skill: {stats['skills']} 个 | "
        f"生效隐私拦截规则: {stats['privacy_rules']} 条"
        + (f" | 扫描待推送提交: {hist_commits} 条" if do_check_history else "")
    )
    print(
        f"阻断项: {len(blockers)} | 告警项: {len(warnings)} | "
        f"外部域名: {len(ext_domains)} 个 | 非文本文件: {len(bin_files)} 个"
    )

    if blockers:
        print("\n[阻断项 - 严禁上传，必须全部修复]")
        for i, item in enumerate(blockers, start=1):
            print(f"  {i}. {item}")

    if warnings:
        print("\n[告警项 - 请逐项确认]")
        for i, item in enumerate(warnings, start=1):
            print(f"  {i}. {item}")

    if ext_domains:
        print("\n[外部域名清单 - 上传前请逐个确认均为公开合法域名]")
        for domain in ext_domains:
            print(f"  - {domain}")

    if bin_files:
        print("\n[非文本/二进制文件清单 - 无法正则扫描，请人工核验截图与元数据]")
        for bf in bin_files:
            print(f"  - {bf}")

    if not blockers and not warnings:
        print("\n审核通过：0 阻断项，0 告警项（请结合上方清单完成完全脱敏终审）。")
    elif not blockers:
        print("\n审核结论：0 阻断项，确认上述告警项与清单后可进入完全脱敏终审与发布确认。")

    return 1 if blockers else 0


if __name__ == "__main__":
    sys.exit(main())
