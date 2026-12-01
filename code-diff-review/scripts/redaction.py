"""Three-tier redaction engine and local private profile loader (stdlib only)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

DEFAULT_PROFILE_ENV = "CODE_DIFF_REVIEW_PROFILE"
DEFAULT_PROFILE_REL = Path(".config") / "code-diff-review" / "profile.json"

SAFE_DOC_HOSTS = {
    "example.com",
    "example.org",
    "example.net",
    "example.invalid",
    "github.com",
    "docs.python.org",
}

FORBIDDEN_PACKAGE_FILENAMES = {
    "profile.json",
    ".env",
    ".env." + "local",
}
FORBIDDEN_PACKAGE_SUFFIXES = (
    ".local.json",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
)
FORBIDDEN_PACKAGE_DIRS = {"review-out"}

# High-confidence credential patterns (secrets tier + none-mode warnings).
SECRET_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "bearer_token",
        re.compile(r"\b(Bearer\s+)[A-Za-z0-9._\-+/=]{16,}"),
        r"\1[REDACTED_TOKEN]",
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{8,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        "prefixed_api_key",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|"
            r"glpat-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9\-]{16,})\b"
        ),
        "[REDACTED_API_KEY]",
    ),
    (
        "secret_assignment_quoted",
        re.compile(
            r"""(?i)(["']?[A-Za-z0-9_]*?(?:api[_-]?(?:key|token)|access[_-]?token|refresh[_-]?token|"""
            r"""auth[_-]?token|secret[_-]?(?:key|token)|client[_-]?(?:secret|key)|app[_-]?secret|"""
            r"""password|passwd|pwd|cookie|authorization)["']?\s*[:=]\s*["'])"""
            r"""(?!\[REDACTED)([^"'\n]{6,})(["'])"""
        ),
        r"\1[REDACTED_SECRET]\3",
    ),
    (
        "secret_assignment_unquoted",
        re.compile(
            r"""(?i)(^|[\s&?;])([A-Za-z0-9_]*?(?:api[_-]?(?:key|token)|access[_-]?token|refresh[_-]?token|"""
            r"""auth[_-]?token|secret[_-]?(?:key|token)|client[_-]?(?:secret|key)|app[_-]?secret|"""
            r"""password|passwd|pwd)\s*[:=]\s*)"""
            r"""(?!["'\[$\{]|true\b|false\b|null\b|none\b)([^\s"'#,;&\n]{6,})""",
            re.MULTILINE,
        ),
        r"\1\2[REDACTED_SECRET]",
    ),
    (
        "uri_credentials",
        re.compile(
            r"(https?|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?|amqp)://"
            r"([^:/\s@]+):([^\s\"'<>`]+)@([A-Za-z0-9.\-:\[\]]+)"
        ),
        r"\1://\2:[REDACTED_PASSWORD]@\4",
    ),
]

HOME_PATH_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    ("macos_home_path", re.compile(r"/Users/[A-Za-z0-9._\-]+(?=/|$|[\s\"'<>`),;:\]])"), "<HOME>"),
    ("linux_home_path", re.compile(r"/home/[A-Za-z0-9._\-]+(?=/|$|[\s\"'<>`),;:\]])"), "<HOME>"),
    (
        "windows_home_path",
        re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._\-]+(?=\\|$|[\s\"'<>`),;:\]])"),
        "<HOME>",
    ),
]

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
URL_RE = re.compile(r"https?://[^\s\"'<>`)\]}]+")
STORAGE_URI_RE = re.compile(r"\b(hdfs|tos|oss|s3|gs|abfs|abfss)://([A-Za-z0-9._\-]+(?:/[^\s\"'<>`)\]}]*)?)")
PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)
DW_TABLE_RE = re.compile(
    r"\b([a-z][a-z0-9_]{1,40})\.((?:ods|dwd|dws|dm|dw|ads|dim|tmp|stg|raw)_[a-z0-9_]{2,64})\b"
)


def _preserve_newlines(raw: str, replacement: str) -> str:
    """Keep line count identical across multi-line matches so diff line numbers never shift."""
    nl_count = raw.count("\n")
    return replacement if nl_count == 0 else replacement + ("\n" * nl_count)


def load_local_profile(
    profile_path: Optional[str] = None,
    auto_discover: bool = True,
) -> Tuple[Dict[str, Any], str]:
    """Load an external local profile JSON; returns (profile, source_enum) without leaking filename.

    Priority: explicit --profile > (when auto_discover) CODE_DIFF_REVIEW_PROFILE env > ~/.config/code-diff-review/profile.json.
    """
    candidates: List[Tuple[Path, str]] = []
    if profile_path:
        candidates.append((Path(profile_path).expanduser(), "explicit"))
    elif auto_discover:
        env_val = os.environ.get(DEFAULT_PROFILE_ENV, "").strip()
        if env_val:
            candidates.append((Path(env_val).expanduser(), "env"))
        else:
            candidates.append((Path.home() / DEFAULT_PROFILE_REL, "default"))

    for path, source_kind in candidates:
        if not path.exists():
            if profile_path:
                raise FileNotFoundError(f"Profile not found: {path}")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Profile must be a JSON object")
        return data, source_kind
    return {}, "none"


def profile_allows_metadata_injection(
    profile: Dict[str, Any],
    profile_source: str,
    repo_identifier: str = "",
) -> bool:
    """Prevent auto-discovered personal profiles from injecting private links/titles into unrelated repos."""
    if not profile or profile_source == "none":
        return False
    if profile_source == "explicit":
        return True
    repo_match = str(profile.get("repoMatch", "")).strip()
    if repo_match and repo_identifier:
        return bool(re.search(repo_match, repo_identifier, re.IGNORECASE))
    return False


class Redactor:
    """Deterministic text redactor supporting none / secrets / strict modes."""

    def __init__(self, mode: str = "secrets", profile: Optional[Dict[str, Any]] = None) -> None:
        if mode not in ("none", "secrets", "strict"):
            raise ValueError(f"Unsupported redact mode: {mode}")
        self.mode = mode
        self.profile = profile or {}
        red_cfg = self.profile.get("redaction") if isinstance(self.profile.get("redaction"), dict) else {}

        self.allowlist: List[str] = [str(x).strip().lower() for x in red_cfg.get("allowlist", []) if x]
        self.internal_domains: List[str] = sorted(
            {str(x).lower().strip() for x in red_cfg.get("internalDomains", []) if x},
            key=len,
            reverse=True,
        )
        self.literal_terms: List[Tuple[str, Optional[str], bool]] = self._parse_literal_terms(
            red_cfg.get("literalTerms", [])
        )
        self.custom_regexes: List[Tuple[str, re.Pattern[str], str]] = self._parse_custom_regexes(
            red_cfg.get("regexRules", [])
        )

        # Deterministic caches keep identical entities aligned across left/right diffs & annotations.
        self._aliases: Dict[Tuple[str, str], str] = {}
        self._counters: Dict[str, int] = {}
        self._hits_by_rule: Dict[str, int] = {}
        self._warnings: List[Dict[str, Any]] = []
        self._hit_contexts: Dict[str, int] = {}

    @staticmethod
    def _parse_literal_terms(raw_terms: Any) -> List[Tuple[str, Optional[str], bool]]:
        parsed: List[Tuple[str, Optional[str], bool]] = []
        if not isinstance(raw_terms, list):
            return parsed
        for item in raw_terms:
            if isinstance(item, str) and item:
                parsed.append((item, None, False))
            elif isinstance(item, dict) and item.get("term"):
                alias = str(item["alias"]) if item.get("alias") else None
                case_sensitive = bool(item.get("caseSensitive", False))
                parsed.append((str(item["term"]), alias, case_sensitive))
        parsed.sort(key=lambda triple: len(triple[0]), reverse=True)
        return parsed

    @staticmethod
    def _parse_custom_regexes(raw_rules: Any) -> List[Tuple[str, re.Pattern[str], str]]:
        compiled: List[Tuple[str, re.Pattern[str], str]] = []
        if not isinstance(raw_rules, list):
            return compiled
        for idx, item in enumerate(raw_rules):
            if not isinstance(item, dict) or not item.get("pattern"):
                continue
            name = str(item.get("name") or f"custom_regex_{idx + 1}")
            prefix = str(item.get("prefix") or "REDACTED")
            compiled.append((name, re.compile(str(item["pattern"])), prefix))
        return compiled

    def _host_matches(self, host: str, pattern: str) -> bool:
        h = host.lower().strip(".")
        p = pattern.lower().strip(".")
        return h == p or h.endswith("." + p)

    def _is_allowlisted(self, text: str, kind: str = "literal") -> bool:
        if not self.allowlist:
            return False
        if kind == "url":
            host = (urlparse(text).hostname or "").lower()
            return bool(host) and any(self._host_matches(host, item) for item in self.allowlist)
        if kind == "email":
            lower = text.lower()
            domain = lower.split("@", 1)[-1]
            return any(lower == item or self._host_matches(domain, item) for item in self.allowlist)
        if kind == "domain":
            return any(self._host_matches(text, item) for item in self.allowlist)
        lower = text.lower()
        return any(lower == item for item in self.allowlist)

    def _record_hit(self, rule: str, context: str, count: int = 1) -> None:
        if count <= 0:
            return
        self._hits_by_rule[rule] = self._hits_by_rule.get(rule, 0) + count
        if context:
            self._hit_contexts[context] = self._hit_contexts.get(context, 0) + count

    def _alias_for(self, category: str, value: str, prefix: str, suffix: str = "") -> str:
        key = (category, value)
        if key not in self._aliases:
            idx = self._counters.get(category, 0) + 1
            self._counters[category] = idx
            self._aliases[key] = f"{prefix}_{idx:02d}{suffix}"
        return self._aliases[key]

    def _apply_secret_rules(self, text: str, context: str) -> str:
        for rule_name, pattern, replacement in SECRET_PATTERNS:
            matches = list(pattern.finditer(text))
            if not matches:
                continue
            if self.mode == "none":
                self._warnings.append(
                    {"rule": rule_name, "context": context, "count": len(matches)}
                )
                continue
            if rule_name == "private_key":
                def _mask_pem(m: re.Match[str], rep: str = replacement) -> str:
                    self._record_hit(rule_name, context)
                    return _preserve_newlines(m.group(0), rep)

                text = pattern.sub(_mask_pem, text)
            else:
                text, count = pattern.subn(replacement, text)
                self._record_hit(rule_name, context, count)
        return text

    def _apply_home_paths(self, text: str, context: str) -> str:
        if self.mode == "none":
            return text
        for rule_name, pattern, replacement in HOME_PATH_PATTERNS:
            text, count = pattern.subn(lambda _m, rep=replacement: rep, text)
            self._record_hit(rule_name, context, count)
        return text

    def _apply_strict_rules(self, text: str, context: str) -> str:
        if self.mode != "strict":
            return text

        # 1. Internal URLs and domains FIRST so literalTerms never break host matching.
        if self.internal_domains:
            def _replace_url(match: re.Match[str]) -> str:
                raw = match.group(0)
                if self._is_allowlisted(raw, kind="url"):
                    return raw
                host = (urlparse(raw).hostname or "").lower()
                if not host or not any(self._host_matches(host, dom) for dom in self.internal_domains):
                    return raw
                self._record_hit("internal_url", context)
                return self._alias_for("internal_url", raw, "https://internal.example/link")

            text = URL_RE.sub(_replace_url, text)

            for domain in self.internal_domains:
                # Match full subdomain chain so nested host prefixes are also masked.
                dom_re = re.compile(
                    r"(?:[A-Za-z0-9\-]+\.)*" + re.escape(domain) + r"\b",
                    re.IGNORECASE,
                )

                def _replace_dom(m: re.Match[str]) -> str:
                    raw = m.group(0)
                    if self._is_allowlisted(raw, kind="domain"):
                        return raw
                    self._record_hit("internal_domain", context)
                    return self._alias_for("internal_domain", raw.lower(), "internal-host", ".example")

                text = dom_re.sub(_replace_dom, text)

        # 2. Storage URIs (hdfs, s3, tos, gs, etc.).
        def _replace_storage(match: re.Match[str]) -> str:
            raw = match.group(0)
            if self._is_allowlisted(raw, kind="literal"):
                return raw
            scheme = match.group(1).lower()
            self._record_hit("storage_uri", context)
            return self._alias_for("storage_uri", raw, f"{scheme}://storage.example/path")

        text = STORAGE_URI_RE.sub(_replace_storage, text)

        # 3. Emails.
        def _replace_email(match: re.Match[str]) -> str:
            raw = match.group(0)
            if self._is_allowlisted(raw, kind="email"):
                return raw
            self._record_hit("email", context)
            return self._alias_for("email", raw.lower(), "user", "@example.invalid")

        text = EMAIL_RE.sub(_replace_email, text)

        # 4. Private RFC1918 IP addresses.
        def _replace_ip(match: re.Match[str]) -> str:
            raw = match.group(0)
            if self._is_allowlisted(raw, kind="literal"):
                return raw
            self._record_hit("private_ip", context)
            return self._alias_for("private_ip", raw, "198.51.100", "")

        text = PRIVATE_IP_RE.sub(_replace_ip, text)

        # 5. Warehouse table names (schema.dwd_xxx).
        def _replace_table(match: re.Match[str]) -> str:
            raw = match.group(0)
            if self._is_allowlisted(raw, kind="literal"):
                return raw
            schema = match.group(1)
            self._record_hit("warehouse_table", context)
            schema_alias = self._alias_for("dw_schema", schema, "db")
            table_alias = self._alias_for("dw_table", raw, "table")
            return f"{schema_alias}.{table_alias}"

        text = DW_TABLE_RE.sub(_replace_table, text)

        # 6. Custom regex rules from local profile.
        for rule_name, pattern, prefix in self.custom_regexes:
            def _replace_custom(match: re.Match[str], r_name: str = rule_name, pfx: str = prefix) -> str:
                raw = match.group(0)
                if self._is_allowlisted(raw, kind="literal"):
                    return raw
                self._record_hit(f"profile_regex:{r_name}", context)
                return _preserve_newlines(raw, self._alias_for(f"regex:{r_name}", raw, pfx))

            text = pattern.sub(_replace_custom, text)

        # 7. Explicit literal terms from local profile (case-insensitive by default).
        for term, explicit_alias, case_sensitive in self.literal_terms:
            if self._is_allowlisted(term, kind="literal"):
                continue
            flags = 0 if case_sensitive else re.IGNORECASE
            pat = re.compile(re.escape(term), flags)
            if not pat.search(text):
                continue
            canonical = term if case_sensitive else term.lower()
            alias = explicit_alias or self._alias_for("term", canonical, "ENTITY")

            def _replace_lit(m: re.Match[str], rep: str = alias) -> str:
                self._record_hit("profile_literal", context)
                return _preserve_newlines(m.group(0), rep)

            text = pat.sub(_replace_lit, text)

        return text

    def redact_text(self, text: str, context: str = "") -> str:
        """Apply configured redaction rules to a text block."""
        if not text:
            return text
        text = self._apply_secret_rules(text, context)
        text = self._apply_home_paths(text, context)
        text = self._apply_strict_rules(text, context)
        return text

    def export_mapping(self) -> Dict[str, Dict[str, str]]:
        """Export local-only reverse mapping (never embed into shareable HTML)."""
        grouped: Dict[str, Dict[str, str]] = {}
        for (category, original), alias in self._aliases.items():
            grouped.setdefault(category, {})[alias] = original
        return grouped

    def report(self) -> Dict[str, Any]:
        """Return safe summary counts without leaking any redacted values."""
        return {
            "mode": self.mode,
            "totalHits": sum(self._hits_by_rule.values()),
            "hitsByRule": dict(sorted(self._hits_by_rule.items())),
            "affectedContexts": len(self._hit_contexts),
            "warnings": list(self._warnings),
        }


def scan_text_for_leaks(
    text: str,
    mode: str = "secrets",
    forbid_terms: Optional[List[str]] = None,
    internal_domains: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Scan generated artifact content for residual secrets or strict-tier leaks."""
    findings: List[Dict[str, Any]] = []
    checks: List[Tuple[str, re.Pattern[str]]] = []

    if mode in ("secrets", "strict"):
        checks.extend((name, pat) for name, pat, _ in SECRET_PATTERNS)
        checks.extend((name, pat) for name, pat, _ in HOME_PATH_PATTERNS)

    if mode == "strict":
        checks.extend(
            [
                ("storage_uri", STORAGE_URI_RE),
                ("private_ip", PRIVATE_IP_RE),
            ]
        )
        for dom in internal_domains or []:
            if dom:
                checks.append((f"internal_domain:{dom}", re.compile(re.escape(dom), re.IGNORECASE)))

    for term in forbid_terms or []:
        if term:
            checks.append((f"forbidden_term:{term}", re.compile(re.escape(term), re.IGNORECASE)))

    for rule_name, pat in checks:
        for m in pat.finditer(text):
            val = m.group(0)
            if rule_name == "email" and val.lower().endswith("@example.invalid"):
                continue
            if rule_name == "storage_uri" and "://storage.example/" in val:
                continue
            findings.append({"rule": rule_name, "snippet": val[:60]})
            if len(findings) >= 50:
                return findings

    if mode == "strict":
        for m in EMAIL_RE.finditer(text):
            val = m.group(0)
            if not val.lower().endswith(("@example.invalid", "@example.com", "@example.org")):
                findings.append({"rule": "email", "snippet": val[:60]})
                if len(findings) >= 50:
                    return findings

    return findings


def _is_safe_doc_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return True
    if host.endswith(".example") or host.endswith(".invalid"):
        return True
    return any(host == safe or host.endswith("." + safe) for safe in SAFE_DOC_HOSTS)


def scan_package_for_leaks(
    root: Path,
    forbid_terms: Optional[List[str]] = None,
    strict_all: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    """Scan a skill directory to verify it is 100% safe to publish publicly.

    Returns (findings, ignored_test_lines_count).
    """
    findings: List[Dict[str, Any]] = []
    ignored_lines = 0
    skip_dirs = {".git", "__pycache__", ".pytest_cache", "node_modules"}
    extra_patterns = [
        (f"forbidden_term:{term}", re.compile(re.escape(term), re.IGNORECASE))
        for term in (forbid_terms or [])
        if term
    ]
    fulltext_patterns: List[Tuple[str, re.Pattern[str]]] = [
        (name, pat) for name, pat, _ in SECRET_PATTERNS
    ] + [
        (name, pat) for name, pat, _ in HOME_PATH_PATTERNS
    ] + [
        ("email", EMAIL_RE),
        ("storage_uri", STORAGE_URI_RE),
        ("private_ip", PRIVATE_IP_RE),
    ] + extra_patterns

    for file_path in sorted(root.rglob("*")):
        rel_parts = file_path.relative_to(root).parts
        if any(part in skip_dirs for part in rel_parts):
            continue
        rel = file_path.relative_to(root).as_posix()

        # Check forbidden directories / filenames (e.g., local profiles or key files).
        if any(part in FORBIDDEN_PACKAGE_DIRS for part in rel_parts):
            findings.append({"file": rel, "line": 0, "rule": "forbidden_dir", "snippet": rel})
            continue
        if not file_path.is_file():
            continue
        lname = file_path.name.lower()
        if lname in FORBIDDEN_PACKAGE_FILENAMES or lname.endswith(FORBIDDEN_PACKAGE_SUFFIXES):
            findings.append({"file": rel, "line": 0, "rule": "forbidden_filename", "snippet": rel})
            continue

        # Scan filename itself against forbid_terms.
        for rule_name, pat in extra_patterns:
            if pat.search(rel):
                findings.append({"file": rel, "line": 0, "rule": rule_name, "snippet": rel})

        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        in_tests = rel_parts[0] == "tests"
        lines = content.splitlines()
        ignored_line_nums = set()
        if in_tests and not strict_all:
            for idx, ln in enumerate(lines, start=1):
                if "audit:ignore" in ln:
                    ignored_line_nums.add(idx)
            ignored_lines += len(ignored_line_nums)

        # Full-text regex scan catches multi-line PEM private keys too.
        for rule_name, pattern in fulltext_patterns:
            for match in pattern.finditer(content):
                line_no = content.count("\n", 0, match.start()) + 1
                if line_no in ignored_line_nums:
                    continue
                findings.append(
                    {
                        "file": rel,
                        "line": line_no,
                        "rule": rule_name,
                        "snippet": match.group(0).replace("\n", " ")[:60],
                    }
                )

        # Check non-example URLs across the whole package.
        for match in URL_RE.finditer(content):
            url = match.group(0)
            if _is_safe_doc_url(url):
                continue
            line_no = content.count("\n", 0, match.start()) + 1
            if line_no in ignored_line_nums:
                continue
            findings.append(
                {
                    "file": rel,
                    "line": line_no,
                    "rule": "non_example_url",
                    "snippet": url[:60],
                }
            )

    return findings, ignored_lines
