"""Diff calculation engine: similarity-paired replaces, UTF-16 token diffs, AST views (stdlib only)."""
from __future__ import annotations

import ast
import difflib
import re
from typing import Any, Dict, List, Optional, Tuple

TOKEN_RE = re.compile(r"\w+|\s+|[^\w\s]", re.UNICODE)
SCOPE_PATTERNS = [
    re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:public|private|protected|static|\s)*(?:class|interface|struct|enum)\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:CREATE(?:\s+OR\s+REPLACE)?\s+(?:TABLE|VIEW|FUNCTION|PROCEDURE)\s+[\w.`]+)", re.IGNORECASE),
    re.compile(r"^\s*(?:WITH\s+)?([A-Za-z_]\w*)\s+AS\s*\(", re.IGNORECASE),
]

MAX_INLINE_DIFF_CHARS = 2000
MAX_DP_CELLS = 4000


def split_lines_exact(text: str) -> Tuple[List[str], bool, bool]:
    """Split text strictly on '\\n' (matching Git line semantics) without breaking on \\x0b/\\u2028.

    Returns (display_lines_without_cr, has_crlf, ends_with_newline).
    """
    if not text:
        return [], False, True
    has_crlf = "\r\n" in text
    ends_with_nl = text.endswith("\n")
    raw_lines = text[:-1].split("\n") if ends_with_nl else text.split("\n")
    clean_lines = [ln[:-1] if ln.endswith("\r") else ln for ln in raw_lines]
    return clean_lines, has_crlf, ends_with_nl


def _utf16_len(text: str) -> int:
    """Measure length in UTF-16 code units so offsets match JavaScript String.prototype.slice()."""
    return len(text.encode("utf-16-le")) // 2


def inline_token_diff(
    left_line: str,
    right_line: str,
    ignore_ws: bool = False,
) -> Tuple[List[List[Any]], List[List[Any]]]:
    """Compute token-level inline diff segments [[changed(0|1), text], ...] for a line pair."""
    if left_line == right_line:
        seg = [[0, left_line]] if left_line else []
        return seg, [list(x) for x in seg]

    if len(left_line) + len(right_line) > MAX_INLINE_DIFF_CHARS:
        return (
            [[1, left_line]] if left_line else [],
            [[1, right_line]] if right_line else [],
        )

    left_tokens = TOKEN_RE.findall(left_line)
    right_tokens = TOKEN_RE.findall(right_line)
    cmp_left = [" " if t.isspace() else t for t in left_tokens] if ignore_ws else left_tokens
    cmp_right = [" " if t.isspace() else t for t in right_tokens] if ignore_ws else right_tokens

    matcher = difflib.SequenceMatcher(None, cmp_left, cmp_right, autojunk=False)
    left_segs: List[List[Any]] = []
    right_segs: List[List[Any]] = []

    def _append(target: List[List[Any]], flag: int, chunk: str) -> None:
        if not chunk:
            return
        if target and target[-1][0] == flag:
            target[-1][1] += chunk
        else:
            target.append([flag, chunk])

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        l_chunk = "".join(left_tokens[i1:i2])
        r_chunk = "".join(right_tokens[j1:j2])
        if tag == "equal":
            _append(left_segs, 0, l_chunk)
            _append(right_segs, 0, r_chunk)
        else:
            l_flag = 0 if (ignore_ws and l_chunk.isspace()) else 1
            r_flag = 0 if (ignore_ws and r_chunk.isspace()) else 1
            _append(left_segs, l_flag, l_chunk)
            _append(right_segs, r_flag, r_chunk)

    return left_segs, right_segs


def segments_to_changed_ranges(segments: List[List[Any]]) -> List[List[int]]:
    """Convert [[flag, text], ...] to UTF-16 character intervals [[start, end], ...] for JS."""
    ranges: List[List[int]] = []
    offset = 0
    for flag, text in segments:
        end = offset + _utf16_len(text)
        if flag == 1 and end > offset:
            ranges.append([offset, end])
        offset = end
    return ranges


def _line_similarity(left: str, right: str, threshold: float, ignore_ws: bool = False) -> float:
    a = " ".join(left.split()) if ignore_ws else left
    b = " ".join(right.split()) if ignore_ws else right
    if a == b:
        return 1.0
    if not a.strip() and not b.strip():
        return 0.9
    if not a.strip() or not b.strip():
        return 0.0
    if len(a) + len(b) > MAX_INLINE_DIFF_CHARS:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.quick_ratio() < threshold:
        return 0.0
    ratio = sm.ratio()
    return ratio if ratio >= threshold else 0.0


def pair_replace_block(
    left_lines: List[str],
    right_lines: List[str],
    left_start: int,
    right_start: int,
    threshold: float = 0.45,
    ignore_ws: bool = False,
) -> List[Dict[str, Any]]:
    """Pair lines in a replace block monotonically only when similarity >= threshold."""
    m, n = len(left_lines), len(right_lines)
    if m == 0:
        return [
            {"kind": "insert", "leftLine": None, "rightLine": right_start + j}
            for j in range(n)
        ]
    if n == 0:
        return [
            {"kind": "delete", "leftLine": left_start + i, "rightLine": None}
            for i in range(m)
        ]

    if m * n > MAX_DP_CELLS:
        rows: List[Dict[str, Any]] = [
            {"kind": "delete", "leftLine": left_start + i, "rightLine": None}
            for i in range(m)
        ]
        rows.extend(
            {"kind": "insert", "leftLine": None, "rightLine": right_start + j}
            for j in range(n)
        )
        return rows

    scores = [
        [_line_similarity(left_lines[i], right_lines[j], threshold, ignore_ws=ignore_ws) for j in range(n)]
        for i in range(m)
    ]

    dp = [[0.0] * (n + 1) for _ in range(m + 1)]
    choice = [[0] * (n + 1) for _ in range(m + 1)]

    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            best = dp[i + 1][j]
            act = 1
            if dp[i][j + 1] > best:
                best = dp[i][j + 1]
                act = 2
            sim = scores[i][j]
            if sim >= threshold:
                cand = sim + 1e-6 + dp[i + 1][j + 1]
                if cand > best:
                    best = cand
                    act = 3
            dp[i][j] = best
            choice[i][j] = act

    rows = []
    i = 0
    j = 0
    while i < m or j < n:
        if i == m:
            rows.append({"kind": "insert", "leftLine": None, "rightLine": right_start + j})
            j += 1
        elif j == n:
            rows.append({"kind": "delete", "leftLine": left_start + i, "rightLine": None})
            i += 1
        else:
            act = choice[i][j]
            if act == 3:
                l_segs, r_segs = inline_token_diff(left_lines[i], right_lines[j], ignore_ws=ignore_ws)
                l_marks = segments_to_changed_ranges(l_segs)
                r_marks = segments_to_changed_ranges(r_segs)
                entry: Dict[str, Any] = {
                    "kind": "replace",
                    "leftLine": left_start + i,
                    "rightLine": right_start + j,
                }
                if l_marks:
                    entry["leftMarks"] = l_marks
                if r_marks:
                    entry["rightMarks"] = r_marks
                rows.append(entry)
                i += 1
                j += 1
            elif act == 1:
                rows.append({"kind": "delete", "leftLine": left_start + i, "rightLine": None})
                i += 1
            else:
                rows.append({"kind": "insert", "leftLine": None, "rightLine": right_start + j})
                j += 1

    return rows


def _extract_python_spans(source_text: str) -> List[Dict[str, Any]]:
    try:
        tree = ast.parse(source_text)
    except SyntaxError:
        return []
    spans: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = getattr(node, "lineno", None)
            end = getattr(node, "end_lineno", start)
            if start is not None:
                spans.append({"name": node.name, "start": start, "end": end or start})
    spans.sort(key=lambda item: (item["start"], -(item["end"] - item["start"])))
    return spans


def _detect_scope_header(
    right_lines: List[str],
    left_lines: List[str],
    right_line: int,
    left_line: int,
    py_spans: Optional[List[Dict[str, Any]]] = None,
) -> str:
    if py_spans and right_line > 0:
        matches = [s for s in py_spans if s["start"] <= right_line <= s["end"]]
        if matches:
            innermost = min(matches, key=lambda s: s["end"] - s["start"])
            return str(innermost["name"])

    lines = right_lines if (right_lines and right_line > 0) else left_lines
    anchor = (right_line if (right_lines and right_line > 0) else left_line) - 1
    anchor = max(0, min(len(lines) - 1, anchor)) if lines else -1
    for idx in range(anchor, max(-1, anchor - 80), -1):
        line = lines[idx]
        for pattern in SCOPE_PATTERNS:
            m = pattern.search(line)
            if m:
                return m.group(1) if m.lastindex else m.group(0).strip()
    return ""


def _opcodes_to_hunks(
    left_lines: List[str],
    right_lines: List[str],
    grouped_opcodes: List[List[Tuple[str, int, int, int, int]]],
    py_spans: Optional[List[Dict[str, Any]]] = None,
    ignore_ws: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    hunks: List[Dict[str, Any]] = []
    added = 0
    removed = 0

    for idx, group in enumerate(grouped_opcodes):
        if not group:
            continue
        first = group[0]
        last = group[-1]
        left_count = last[2] - first[1]
        right_count = last[4] - first[3]
        # Standard unified diff uses 0 as start line when that side has 0 lines.
        left_start = (first[1] + 1) if left_count > 0 else 0
        right_start = (first[3] + 1) if right_count > 0 else 0

        rows: List[Dict[str, Any]] = []
        first_changed_right = 0
        first_changed_left = 0

        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for offset in range(i2 - i1):
                    rows.append(
                        {
                            "kind": "equal",
                            "leftLine": i1 + offset + 1,
                            "rightLine": j1 + offset + 1,
                        }
                    )
            elif tag == "delete":
                removed += i2 - i1
                if not first_changed_left:
                    first_changed_left = i1 + 1
                for i in range(i1, i2):
                    rows.append({"kind": "delete", "leftLine": i + 1, "rightLine": None})
            elif tag == "insert":
                added += j2 - j1
                if not first_changed_right:
                    first_changed_right = j1 + 1
                for j in range(j1, j2):
                    rows.append({"kind": "insert", "leftLine": None, "rightLine": j + 1})
            elif tag == "replace":
                removed += i2 - i1
                added += j2 - j1
                if not first_changed_left:
                    first_changed_left = i1 + 1
                if not first_changed_right:
                    first_changed_right = j1 + 1
                rows.extend(
                    pair_replace_block(
                        left_lines[i1:i2],
                        right_lines[j1:j2],
                        left_start=i1 + 1,
                        right_start=j1 + 1,
                        ignore_ws=ignore_ws,
                    )
                )

        # Anchor scope header on the first changed line rather than leading context lines.
        scope = _detect_scope_header(
            right_lines,
            left_lines,
            right_line=first_changed_right or right_start,
            left_line=first_changed_left or left_start,
            py_spans=py_spans,
        )
        hunks.append(
            {
                "id": f"h{idx}",
                "leftStart": left_start,
                "leftCount": left_count,
                "rightStart": right_start,
                "rightCount": right_count,
                "scope": scope,
                "rows": rows,
            }
        )

    return hunks, {"added": added, "removed": removed}


def build_full_aligned_rows(
    left_lines: List[str],
    right_lines: List[str],
) -> List[Dict[str, Any]]:
    """Build complete aligned row list (no folding) with UTF-16 token-level inline marks."""
    matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)
    rows: List[Dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                rows.append(
                    {
                        "kind": "equal",
                        "leftLine": i1 + offset + 1,
                        "rightLine": j1 + offset + 1,
                    }
                )
        elif tag == "delete":
            for i in range(i1, i2):
                rows.append({"kind": "delete", "leftLine": i + 1, "rightLine": None})
        elif tag == "insert":
            for j in range(j1, j2):
                rows.append({"kind": "insert", "leftLine": None, "rightLine": j + 1})
        elif tag == "replace":
            rows.extend(
                pair_replace_block(
                    left_lines[i1:i2],
                    right_lines[j1:j2],
                    left_start=i1 + 1,
                    right_start=j1 + 1,
                )
            )
    return rows


def _normalize_python_ast(source_text: str) -> Optional[List[str]]:
    if not source_text.strip():
        return []
    try:
        tree = ast.parse(source_text)
    except SyntaxError:
        return None
    return ast.unparse(tree).splitlines()


def extract_python_symbols(left_text: str, right_text: str) -> List[Dict[str, Any]]:
    """Compare Python functions and classes by AST structure (ignoring comments/formatting)."""

    def _collect(text: str) -> Dict[str, Tuple[str, str, int]]:
        if not text.strip():
            return {}
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return {}
        found: Dict[str, Tuple[str, str, int]] = {}

        def _visit(body: List[ast.stmt], prefix: str = "") -> None:
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    qual = f"{prefix}{node.name}"
                    kind = "class" if isinstance(node, ast.ClassDef) else "function"
                    dump = ast.dump(node, include_attributes=False)
                    found[qual] = (kind, dump, getattr(node, "lineno", 1))
                    if isinstance(node, ast.ClassDef):
                        _visit(node.body, prefix=f"{qual}.")

        _visit(tree.body)
        return found

    left_syms = _collect(left_text)
    right_syms = _collect(right_text)
    ordered_names = list(right_syms.keys()) + [k for k in left_syms.keys() if k not in right_syms]

    results: List[Dict[str, Any]] = []
    for name in ordered_names:
        in_left = name in left_syms
        in_right = name in right_syms
        if in_left and in_right:
            l_kind, l_dump, l_line = left_syms[name]
            r_kind, r_dump, r_line = right_syms[name]
            status = "unchanged" if (l_kind == r_kind and l_dump == r_dump) else "modified"
            results.append(
                {
                    "name": name,
                    "kind": r_kind,
                    "status": status,
                    "leftLine": l_line,
                    "rightLine": r_line,
                }
            )
        elif in_right:
            r_kind, _, r_line = right_syms[name]
            results.append(
                {
                    "name": name,
                    "kind": r_kind,
                    "status": "added",
                    "leftLine": None,
                    "rightLine": r_line,
                }
            )
        else:
            l_kind, _, l_line = left_syms[name]
            results.append(
                {
                    "name": name,
                    "kind": l_kind,
                    "status": "deleted",
                    "leftLine": l_line,
                    "rightLine": None,
                }
            )
    return results


def build_file_diff_views(
    left_lines: List[str],
    right_lines: List[str],
    ext: str = "",
    context_lines: int = 3,
) -> Dict[str, Any]:
    """Compute raw, ignoreWs, and (for Python) AST logic diff views."""
    py_spans = _extract_python_spans("\n".join(right_lines)) if ext.lower() == "py" else None

    raw_matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)
    raw_groups = list(raw_matcher.get_grouped_opcodes(n=context_lines))
    raw_hunks, raw_stats = _opcodes_to_hunks(left_lines, right_lines, raw_groups, py_spans=py_spans)

    views: Dict[str, Any] = {
        "raw": {
            "hunks": raw_hunks,
            "stats": raw_stats,
        }
    }

    norm_left = [" ".join(line.split()) for line in left_lines]
    norm_right = [" ".join(line.split()) for line in right_lines]
    ws_matcher = difflib.SequenceMatcher(None, norm_left, norm_right, autojunk=False)
    ws_groups = list(ws_matcher.get_grouped_opcodes(n=context_lines))
    ws_hunks, ws_stats = _opcodes_to_hunks(
        left_lines,
        right_lines,
        ws_groups,
        py_spans=py_spans,
        ignore_ws=True,
    )
    views["ignoreWs"] = {
        "hunks": ws_hunks,
        "stats": ws_stats,
    }

    if ext.lower() == "py":
        ast_left = _normalize_python_ast("\n".join(left_lines))
        ast_right = _normalize_python_ast("\n".join(right_lines))
        if ast_left is not None and ast_right is not None:
            ast_spans = _extract_python_spans("\n".join(ast_right))
            ast_matcher = difflib.SequenceMatcher(None, ast_left, ast_right, autojunk=False)
            ast_groups = list(ast_matcher.get_grouped_opcodes(n=context_lines))
            ast_hunks, ast_stats = _opcodes_to_hunks(
                ast_left, ast_right, ast_groups, py_spans=ast_spans
            )
            views["logic"] = {
                "hunks": ast_hunks,
                "stats": ast_stats,
                "left": ast_left,
                "right": ast_right,
            }

    return views


def _raw_lines_with_eol(text: str) -> List[str]:
    """Split raw text strictly on '\\n' preserving '\\r' and trailing newline semantics."""
    if not text:
        return []
    parts = text.split("\n")
    if text.endswith("\n"):
        return [p + "\n" for p in parts[:-1]]
    return [p + "\n" for p in parts[:-1]] + [parts[-1]]


def build_unified_diff(
    old_path: str,
    new_path: str,
    left_lines: List[str],
    right_lines: List[str],
    status: str = "M",
    context_lines: int = 3,
    is_binary: bool = False,
    old_mode: str = "100644",
    new_mode: str = "100644",
    left_raw: Optional[str] = None,
    right_raw: Optional[str] = None,
) -> str:
    """Produce a git-apply-compatible unified diff block with modes and no-newline markers."""
    from_label = "/dev/null" if status == "A" else f"a/{old_path}"
    to_label = "/dev/null" if status == "D" else f"b/{new_path}"
    header_lines = [f"diff --git a/{old_path or new_path} b/{new_path or old_path}"]

    if status == "A":
        header_lines.append(f"new file mode {new_mode}")
    elif status == "D":
        header_lines.append(f"deleted file mode {old_mode}")
    else:
        if old_mode and new_mode and old_mode != new_mode:
            header_lines.append(f"old mode {old_mode}")
            header_lines.append(f"new mode {new_mode}")
        if status == "R" and old_path != new_path:
            header_lines.append(f"rename from {old_path}")
            header_lines.append(f"rename to {new_path}")

    if is_binary:
        header_lines.append(f"Binary files {from_label} and {to_label} differ")
        return "\n".join(header_lines) + "\n"

    # Prefer exact raw strings (with \r and trailing \n) so git apply --check succeeds.
    if left_raw is not None and right_raw is not None:
        l_seq = _raw_lines_with_eol(left_raw)
        r_seq = _raw_lines_with_eol(right_raw)
    else:
        l_seq = [ln + "\n" for ln in left_lines]
        r_seq = [ln + "\n" for ln in right_lines]

    matcher = difflib.SequenceMatcher(None, l_seq, r_seq, autojunk=False)
    groups = list(matcher.get_grouped_opcodes(n=context_lines))

    if not groups:
        # Preserve empty new/deleted files, renames, or chmod-only changes.
        if status in ("A", "D", "R") or (old_mode != new_mode):
            return "\n".join(header_lines) + "\n"
        return ""

    out_lines = list(header_lines)
    out_lines.append(f"--- {from_label}")
    out_lines.append(f"+++ {to_label}")

    def _fmt_range(start: int, stop: int) -> str:
        length = stop - start
        if length == 0:
            return f"{start},0"
        return f"{start + 1},{length}"

    for group in groups:
        first, last = group[0], group[-1]
        out_lines.append(f"@@ -{_fmt_range(first[1], last[2])} +{_fmt_range(first[3], last[4])} @@")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for ln in l_seq[i1:i2]:
                    has_nl = ln.endswith("\n")
                    out_lines.append(" " + (ln[:-1] if has_nl else ln))
                    if not has_nl:
                        out_lines.append("\\ No newline at end of file")
            else:
                if tag in ("replace", "delete"):
                    for ln in l_seq[i1:i2]:
                        has_nl = ln.endswith("\n")
                        out_lines.append("-" + (ln[:-1] if has_nl else ln))
                        if not has_nl:
                            out_lines.append("\\ No newline at end of file")
                if tag in ("replace", "insert"):
                    for ln in r_seq[j1:j2]:
                        has_nl = ln.endswith("\n")
                        out_lines.append("+" + (ln[:-1] if has_nl else ln))
                        if not has_nl:
                            out_lines.append("\\ No newline at end of file")

    return "\n".join(out_lines) + "\n"
