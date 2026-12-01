#!/usr/bin/env python3
"""Offline annotated code-diff review generator (Python 3.9+ stdlib only).

Subcommands:
  extract        Collect Git or file/dir pair snapshots -> review-data.json, changes.diff, annotations.skeleton.json
  render         Merge review-data.json + optional annotations.json into self-contained changes-review.html
  verify         Validate generated HTML & diff (CSP, anchors, patch cleanliness, redaction policy)
  audit-package  Scan this skill package to ensure 100% OSS-safe desensitization before publishing
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
DEFAULT_TEMPLATE = SKILL_ROOT / "assets" / "review_template.html"
GIT_EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from diff_engine import (  # noqa: E402
    build_file_diff_views,
    build_full_aligned_rows,
    build_unified_diff,
    extract_python_symbols,
    split_lines_exact,
)
from redaction import (  # noqa: E402
    Redactor,
    load_local_profile,
    profile_allows_metadata_injection,
    scan_package_for_leaks,
    scan_text_for_leaks,
)

SKIP_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".venv",
    "venv",
    ".DS_Store",
}


def sha256_bytes(payload: Optional[bytes]) -> str:
    if payload is None:
        return ""
    return hashlib.sha256(payload).hexdigest()


def is_binary_bytes(payload: Optional[bytes]) -> Tuple[bool, str]:
    """Return (is_binary, decoded_text)."""
    if payload is None:
        return False, ""
    if b"\x00" in payload[:8192]:
        return True, ""
    try:
        return False, payload.decode("utf-8")
    except UnicodeDecodeError:
        return True, ""


def sanitize_url(url: Optional[str]) -> str:
    if not url:
        return ""
    cleaned = str(url).strip()
    if cleaned.startswith(("https://", "http://")):
        return cleaned
    return ""


def _render_link_template(template: Optional[str], variables: Dict[str, str]) -> str:
    if not template:
        return ""
    encoded = {
        k: quote(v, safe="/") if k in ("path", "oldPath") else quote(v, safe="")
        for k, v in variables.items()
    }
    try:
        return sanitize_url(template.format(**encoded))
    except (KeyError, ValueError):
        return ""


def _read_path_safely(path: Path) -> Tuple[Optional[bytes], str, bool]:
    """Read file or symlink target without dereferencing symlinks outside workspace.

    Returns (bytes_or_none, git_mode, is_symlink).
    """
    if path.is_symlink():
        target = os.readlink(path)
        return target.encode("utf-8", errors="replace"), "120000", True
    if not path.is_file():
        return None, "100644", False
    st = path.lstat()
    mode = "100755" if (st.st_mode & stat.S_IXUSR) else "100644"
    return path.read_bytes(), mode, False


def _git(repo: Path, args: List[str], binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=not binary,
        check=False,
    )


def _git_show_bytes(repo: Path, ref: str, rel_path: str) -> Optional[bytes]:
    if ref == GIT_EMPTY_TREE_SHA:
        return None
    res = _git(repo, ["show", f"{ref}:{rel_path}"], binary=True)
    if res.returncode != 0:
        return None
    return res.stdout


def _collect_git_entries(
    repo: Path,
    git_base: str,
    git_head: str,
    include_untracked: bool,
    path_filters: List[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    top_res = _git(repo, ["rev-parse", "--show-toplevel"])
    if top_res.returncode != 0:
        raise RuntimeError(f"Not a git repository: {repo}")
    top_repo = Path(top_res.stdout.strip()).resolve()
    caller_dir = repo.resolve()

    # Translate path filters relative to caller_dir into repo-root pathspecs.
    norm_filters: List[str] = []
    for p in path_filters:
        candidate = (caller_dir / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
        try:
            norm_filters.append(candidate.relative_to(top_repo).as_posix())
        except ValueError:
            norm_filters.append(p)

    # Handle unborn HEAD (fresh git init with 0 commits).
    unborn_head = False
    base_sha_res = _git(top_repo, ["rev-parse", "--verify", f"{git_base}^{{commit}}"])
    if base_sha_res.returncode != 0:
        if git_base == "HEAD":
            head_sym = _git(top_repo, ["symbolic-ref", "--short", "HEAD"])
            if head_sym.returncode == 0:
                unborn_head = True
                effective_base = GIT_EMPTY_TREE_SHA
                base_sha = "(empty-tree)"
            else:
                raise RuntimeError(f"Invalid git base ref: {git_base}")
        else:
            # Allow treeish such as the empty tree hash.
            tree_res = _git(top_repo, ["rev-parse", "--verify", f"{git_base}^{{tree}}"])
            if tree_res.returncode != 0:
                raise RuntimeError(f"Invalid git base ref: {git_base}")
            effective_base = tree_res.stdout.strip()
            base_sha = effective_base
    else:
        effective_base = git_base
        base_sha = base_sha_res.stdout.strip()

    is_worktree = git_head.upper() == "WORKTREE"
    if is_worktree:
        head_sha_res = _git(top_repo, ["rev-parse", "--verify", "HEAD"])
        head_sha = head_sha_res.stdout.strip() if head_sha_res.returncode == 0 else "WORKTREE"
        branch_res = _git(top_repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
        if unborn_head:
            branch = _git(top_repo, ["symbolic-ref", "--short", "HEAD"]).stdout.strip() or "main"
        diff_args = ["diff", "--raw", "-M", "-z", effective_base]
    else:
        head_sha_res = _git(top_repo, ["rev-parse", "--verify", f"{git_head}^{{commit}}"])
        if head_sha_res.returncode != 0:
            raise RuntimeError(f"Invalid git head ref: {git_head}")
        head_sha = head_sha_res.stdout.strip()
        branch = git_head
        diff_args = ["diff", "--raw", "-M", "-z", effective_base, git_head]

    if norm_filters:
        diff_args.extend(["--", *norm_filters])

    res = _git(top_repo, diff_args, binary=True)
    if res.returncode != 0:
        raise RuntimeError(f"git diff failed: {res.stderr.decode('utf-8', errors='replace')}")

    # Parse `git diff --raw -z`: ":old_mode new_mode old_sha new_sha STATUS\0path1\0[path2\0]"
    parts = res.stdout.split(b"\x00")
    entries: List[Dict[str, Any]] = []
    seen_paths = set()
    idx = 0
    while idx < len(parts):
        header_raw = parts[idx]
        idx += 1
        if not header_raw:
            continue
        header_str = header_raw.decode("utf-8", errors="replace")
        if not header_str.startswith(":"):
            continue
        fields = header_str[1:].split()
        if len(fields) < 5:
            continue
        old_mode, new_mode, _old_sha, _new_sha, raw_status = fields[:5]
        code = raw_status[:1]

        if code in ("R", "C"):
            if idx + 1 >= len(parts):
                break
            old_path = parts[idx].decode("utf-8", errors="replace")
            new_path = parts[idx + 1].decode("utf-8", errors="replace")
            idx += 2
            status = "R" if code == "R" else "A"
        else:
            if idx >= len(parts):
                break
            old_path = parts[idx].decode("utf-8", errors="replace")
            new_path = old_path
            idx += 1
            status = code if code in ("A", "D", "M") else "M"

        # Submodule (gitlink) entries are represented concisely without failing hash checks.
        if old_mode == "160000" or new_mode == "160000":
            left_bytes = f"Subproject commit {_old_sha}\n".encode("utf-8") if status != "A" else None
            right_bytes = f"Subproject commit {_new_sha}\n".encode("utf-8") if status != "D" else None
            is_symlink = False
        else:
            left_bytes = None if status == "A" else _git_show_bytes(top_repo, effective_base, old_path)
            is_symlink = old_mode == "120000" or new_mode == "120000"
            if status == "D":
                right_bytes = None
            elif is_worktree:
                disk_path = top_repo / new_path
                right_bytes, disk_mode, disk_sym = _read_path_safely(disk_path)
                if disk_sym:
                    is_symlink = True
                    new_mode = "120000"
                elif new_mode == "000000":
                    new_mode = disk_mode
            else:
                right_bytes = _git_show_bytes(top_repo, git_head, new_path)

        seen_paths.add(new_path)
        entries.append(
            {
                "id": new_path,
                "path": new_path,
                "oldPath": old_path if old_path != new_path else None,
                "status": status,
                "oldMode": old_mode if old_mode != "000000" else new_mode,
                "newMode": new_mode if new_mode != "000000" else old_mode,
                "isSymlink": is_symlink,
                "leftBytes": left_bytes,
                "rightBytes": right_bytes,
            }
        )

    untracked_count = 0
    if is_worktree and include_untracked:
        untracked_args = ["ls-files", "--others", "--exclude-standard", "-z"]
        if norm_filters:
            untracked_args.extend(["--", *norm_filters])
        u_res = _git(top_repo, untracked_args, binary=True)
        if u_res.returncode == 0:
            for raw in u_res.stdout.split(b"\x00"):
                if not raw:
                    continue
                rel = raw.decode("utf-8", errors="replace")
                if rel in seen_paths:
                    continue
                disk_path = top_repo / rel
                right_bytes, disk_mode, disk_sym = _read_path_safely(disk_path)
                if right_bytes is None:
                    continue
                untracked_count += 1
                entries.append(
                    {
                        "id": rel,
                        "path": rel,
                        "oldPath": None,
                        "status": "A",
                        "oldMode": disk_mode,
                        "newMode": disk_mode,
                        "isSymlink": disk_sym,
                        "leftBytes": None,
                        "rightBytes": right_bytes,
                        "untracked": True,
                    }
                )

    entries.sort(key=lambda item: item["path"])
    remote_res = _git(top_repo, ["remote", "get-url", "origin"])
    remote_id = (remote_res.stdout.strip() if remote_res.returncode == 0 else "") + " " + top_repo.name

    meta = {
        "mode": "git",
        "repoName": top_repo.name,
        "leftRef": "(empty)" if unborn_head else git_base,
        "leftCommit": base_sha[:12],
        "rightRef": f"{branch or 'HEAD'} (worktree)" if is_worktree else git_head,
        "rightCommit": f"{head_sha[:12]}+worktree" if is_worktree else head_sha[:12],
        "includesUntracked": bool(is_worktree and include_untracked),
        "untrackedCount": untracked_count,
    }
    return entries, meta, remote_id


def _walk_files_safely(root: Path) -> Dict[str, Path]:
    """Walk directory tree without descending into symlinked directories."""
    files: Dict[str, Path] = {}
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIR_NAMES and not (Path(dirpath) / d).is_symlink()
        )
        for fname in sorted(filenames):
            if fname in SKIP_DIR_NAMES:
                continue
            full = Path(dirpath) / fname
            rel = full.relative_to(root_resolved).as_posix()
            files[rel] = full
    return files


def _collect_pair_entries(left_path: Path, right_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not left_path.exists() and not left_path.is_symlink():
        raise FileNotFoundError(f"Left path not found: {left_path}")
    if not right_path.exists() and not right_path.is_symlink():
        raise FileNotFoundError(f"Right path not found: {right_path}")

    entries: List[Dict[str, Any]] = []
    if (left_path.is_file() or left_path.is_symlink()) and (right_path.is_file() or right_path.is_symlink()):
        l_bytes, l_mode, l_sym = _read_path_safely(left_path)
        r_bytes, r_mode, r_sym = _read_path_safely(right_path)
        entries.append(
            {
                "id": right_path.name,
                "path": right_path.name,
                "oldPath": left_path.name if left_path.name != right_path.name else None,
                "status": "M",
                "oldMode": l_mode,
                "newMode": r_mode,
                "isSymlink": l_sym or r_sym,
                "leftBytes": l_bytes,
                "rightBytes": r_bytes,
            }
        )
    elif left_path.is_dir() and right_path.is_dir():
        left_files = _walk_files_safely(left_path)
        right_files = _walk_files_safely(right_path)
        all_rels = sorted(set(left_files.keys()) | set(right_files.keys()))
        for rel in all_rels:
            l_file = left_files.get(rel)
            r_file = right_files.get(rel)
            l_bytes, l_mode, l_sym = _read_path_safely(l_file) if l_file else (None, "100644", False)
            r_bytes, r_mode, r_sym = _read_path_safely(r_file) if r_file else (None, "100644", False)
            if l_bytes is not None and r_bytes is not None and l_bytes == r_bytes and l_mode == r_mode:
                continue
            status = "A" if l_bytes is None else "D" if r_bytes is None else "M"
            entries.append(
                {
                    "id": rel,
                    "path": rel,
                    "oldPath": None,
                    "status": status,
                    "oldMode": l_mode if l_bytes is not None else r_mode,
                    "newMode": r_mode if r_bytes is not None else l_mode,
                    "isSymlink": l_sym or r_sym,
                    "leftBytes": l_bytes,
                    "rightBytes": r_bytes,
                }
            )
    else:
        raise ValueError("--left and --right must both be files or both be directories")

    meta = {
        "mode": "pair",
        "leftRef": left_path.name,
        "rightRef": right_path.name,
    }
    return entries, meta


def _collect_manifest_pairs(manifest_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = raw["pairs"] if isinstance(raw, dict) and "pairs" in raw else raw
    if not isinstance(items, list):
        raise ValueError("Pairs manifest must be a JSON list or an object with 'pairs'")
    base_dir = manifest_path.resolve().parent
    entries: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        left_raw_p = item.get("left")
        right_raw_p = item.get("right")
        left_p = (base_dir / left_raw_p) if left_raw_p else None
        right_p = (base_dir / right_raw_p) if right_raw_p else None

        if left_p is not None and not left_p.exists() and not left_p.is_symlink():
            raise FileNotFoundError(f"Manifest pair[{idx}] left path not found: {left_raw_p}")
        if right_p is not None and not right_p.exists() and not right_p.is_symlink():
            raise FileNotFoundError(f"Manifest pair[{idx}] right path not found: {right_raw_p}")

        l_bytes, l_mode, l_sym = _read_path_safely(left_p) if left_p else (None, "100644", False)
        r_bytes, r_mode, r_sym = _read_path_safely(right_p) if right_p else (None, "100644", False)
        path_key = str(
            item.get("id")
            or item.get("path")
            or (right_p.name if right_p else left_p.name if left_p else f"pair_{idx + 1}")
        )
        old_path = (
            left_p.name
            if (left_p and right_p and left_p.name != right_p.name)
            else item.get("oldPath")
        )
        status = "A" if l_bytes is None else "D" if r_bytes is None else "M"
        entries.append(
            {
                "id": path_key,
                "path": path_key,
                "oldPath": old_path,
                "title": item.get("title") or path_key,
                "status": status,
                "oldMode": l_mode if l_bytes is not None else r_mode,
                "newMode": r_mode if r_bytes is not None else l_mode,
                "isSymlink": l_sym or r_sym,
                "leftBytes": l_bytes,
                "rightBytes": r_bytes,
                "leftLabel": item.get("leftLabel") or "",
                "rightLabel": item.get("rightLabel") or "",
                "leftUrl": item.get("leftUrl") or "",
                "rightUrl": item.get("rightUrl") or "",
            }
        )
    meta = {
        "mode": "manifest",
        "leftRef": raw.get("leftRef", "Baseline") if isinstance(raw, dict) else "Baseline",
        "rightRef": raw.get("rightRef", "Current") if isinstance(raw, dict) else "Current",
    }
    return entries, meta


def _apply_diff_only_pruning(
    left_lines: List[str],
    right_lines: List[str],
    views: Dict[str, Any],
) -> Tuple[List[str], List[str]]:
    """Keep only lines referenced by hunks when --diff-only is enabled (for minimal strict sharing)."""
    keep_left = set()
    keep_right = set()
    for view_name in ("raw", "ignoreWs"):
        v = views.get(view_name)
        if not v:
            continue
        for h in v.get("hunks", []):
            for row in h.get("rows", []):
                if row.get("leftLine"):
                    keep_left.add(row["leftLine"])
                if row.get("rightLine"):
                    keep_right.add(row["rightLine"])
    pruned_left = [ln if (i + 1) in keep_left else "" for i, ln in enumerate(left_lines)]
    pruned_right = [ln if (i + 1) in keep_right else "" for i, ln in enumerate(right_lines)]
    return pruned_left, pruned_right


def _build_file_record(
    entry: Dict[str, Any],
    redactor: Redactor,
    profile: Dict[str, Any],
    meta: Dict[str, Any],
    allow_links: bool,
    allow_profile_meta: bool,
    diff_only: bool,
    max_lines: int,
    max_bytes: int,
    context_lines: int,
) -> Tuple[Dict[str, Any], str]:
    raw_path = entry["path"]
    raw_old_path = entry.get("oldPath")
    status = entry["status"]
    old_mode = entry.get("oldMode", "100644")
    new_mode = entry.get("newMode", "100644")

    # Redact paths, titles, and labels through the same Redactor instance so strict mode never leaks paths.
    path = redactor.redact_text(raw_path, context=f"path:{raw_path}")
    old_path = (
        redactor.redact_text(raw_old_path, context=f"oldPath:{raw_old_path}")
        if raw_old_path
        else None
    )
    file_id = redactor.redact_text(entry["id"], context=f"id:{entry['id']}")
    title = redactor.redact_text(entry.get("title") or raw_path, context=f"title:{raw_path}")
    left_label = redactor.redact_text(entry.get("leftLabel") or "", context=f"label:{raw_path}")
    right_label = redactor.redact_text(entry.get("rightLabel") or "", context=f"label:{raw_path}")
    ext = Path(raw_path).suffix.lstrip(".").lower()

    left_bytes: Optional[bytes] = entry.get("leftBytes")
    right_bytes: Optional[bytes] = entry.get("rightBytes")

    left_bin, left_text_raw = is_binary_bytes(left_bytes)
    right_bin, right_text_raw = is_binary_bytes(right_bytes)
    is_binary = left_bin or right_bin

    link_tpls = (
        profile.get("linkTemplates")
        if (allow_profile_meta and isinstance(profile.get("linkTemplates"), dict))
        else {}
    )
    link_vars = {
        "path": raw_path,
        "oldPath": raw_old_path or raw_path,
        "leftRef": str(meta.get("_rawLeftRef", meta.get("leftRef", ""))),
        "rightRef": str(meta.get("_rawRightRef", meta.get("rightRef", ""))),
        "fileId": entry["id"],
    }
    left_url = (
        sanitize_url(entry.get("leftUrl"))
        or _render_link_template(link_tpls.get("leftUrl"), link_vars)
        if allow_links
        else ""
    )
    right_url = (
        sanitize_url(entry.get("rightUrl"))
        or _render_link_template(link_tpls.get("rightUrl"), link_vars)
        if allow_links
        else ""
    )

    meta_changes: List[str] = []
    if status not in ("A", "D") and old_mode != new_mode:
        meta_changes.append(f"mode: {old_mode} → {new_mode}")
    if entry.get("isSymlink"):
        meta_changes.append("symlink target")

    record: Dict[str, Any] = {
        "id": file_id,
        "path": path,
        "oldPath": old_path,
        "title": title,
        "ext": ext,
        "status": status,
        "oldMode": old_mode,
        "newMode": new_mode,
        "untracked": bool(entry.get("untracked", False)),
        "isSymlink": bool(entry.get("isSymlink", False)),
        "isBinary": is_binary,
        "truncated": False,
        "diffOnly": diff_only,
        "metaChanges": meta_changes,
        "leftSize": len(left_bytes) if left_bytes is not None else 0,
        "rightSize": len(right_bytes) if right_bytes is not None else 0,
        "hashScope": "raw" if redactor.mode == "none" else "redacted",
        "leftHash": "",
        "rightHash": "",
        "leftLabel": left_label,
        "rightLabel": right_label,
        "leftUrl": left_url,
        "rightUrl": right_url,
    }

    if is_binary:
        record["hashScope"] = "raw"
        record["leftHash"] = sha256_bytes(left_bytes)
        record["rightHash"] = sha256_bytes(right_bytes)
        record["source"] = {"left": [], "right": []}
        record["views"] = {"raw": {"hunks": [], "stats": {"added": 0, "removed": 0}}}
        record["fullRows"] = []
        record["symbols"] = []
        patch = build_unified_diff(
            old_path=old_path or path,
            new_path=path,
            left_lines=[],
            right_lines=[],
            status=status,
            is_binary=True,
            old_mode=old_mode,
            new_mode=new_mode,
        )
        return record, patch

    # Apply redaction BEFORE hashing/diffing so pre-redaction secrets cannot be brute-forced from HTML hashes.
    left_text = redactor.redact_text(left_text_raw, context=f"left:{raw_old_path or raw_path}")
    right_text = redactor.redact_text(right_text_raw, context=f"right:{raw_path}")

    record["leftHash"] = sha256_bytes(left_text.encode("utf-8")) if left_bytes is not None else ""
    record["rightHash"] = sha256_bytes(right_text.encode("utf-8")) if right_bytes is not None else ""

    left_lines, left_crlf, left_nl = split_lines_exact(left_text)
    right_lines, right_crlf, right_nl = split_lines_exact(right_text)
    if status == "M":
        if left_crlf != right_crlf:
            meta_changes.append(f"line-endings: {'CRLF' if left_crlf else 'LF'} → {'CRLF' if right_crlf else 'LF'}")
        if left_nl != right_nl:
            meta_changes.append(
                f"trailing-newline: {'yes' if left_nl else 'no'} → {'yes' if right_nl else 'no'}"
            )

    too_large = (
        len(left_lines) > max_lines
        or len(right_lines) > max_lines
        or len(left_text.encode("utf-8")) > max_bytes
        or len(right_text.encode("utf-8")) > max_bytes
    )

    patch = build_unified_diff(
        old_path=old_path or path,
        new_path=path,
        left_lines=left_lines,
        right_lines=right_lines,
        status=status,
        context_lines=context_lines,
        is_binary=False,
        old_mode=old_mode,
        new_mode=new_mode,
        left_raw=left_text,
        right_raw=right_text,
    )

    if too_large:
        added = sum(1 for ln in patch.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in patch.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        record["truncated"] = True
        record["truncateReason"] = (
            f"File exceeds interactive display limit ({len(left_lines)}/{len(right_lines)} lines; "
            f"max {max_lines} lines / {max_bytes} bytes). Inspect changes.diff directly."
        )
        record["source"] = {"left": [], "right": []}
        record["views"] = {"raw": {"hunks": [], "stats": {"added": added, "removed": removed}}}
        record["fullRows"] = []
        record["symbols"] = []
        return record, patch

    views = build_file_diff_views(left_lines, right_lines, ext=ext, context_lines=context_lines)
    symbols = extract_python_symbols(left_text, right_text) if ext == "py" else []

    if diff_only:
        pruned_left, pruned_right = _apply_diff_only_pruning(left_lines, right_lines, views)
        views.pop("logic", None)
        record["source"] = {"left": pruned_left, "right": pruned_right}
        record["fullRows"] = []
    else:
        record["source"] = {"left": left_lines, "right": right_lines}
        record["fullRows"] = build_full_aligned_rows(left_lines, right_lines)

    record["views"] = views
    record["symbols"] = symbols
    return record, patch


def _build_annotations_skeleton(data: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a compact skeleton so an agent only writes concise explanations."""
    files_skel: Dict[str, Any] = {}
    for f in data["files"]:
        hunks_skel: Dict[str, Any] = {}
        left_src = f["source"]["left"]
        right_src = f["source"]["right"]
        for h in f["views"]["raw"]["hunks"]:
            sample_lines: List[str] = []
            for row in h["rows"]:
                if row["kind"] == "equal":
                    continue
                if row["kind"] in ("delete", "replace") and row["leftLine"]:
                    sample_lines.append("-" + left_src[row["leftLine"] - 1].strip()[:100])
                if row["kind"] in ("insert", "replace") and row["rightLine"]:
                    sample_lines.append("+" + right_src[row["rightLine"] - 1].strip()[:100])
                if len(sample_lines) >= 4:
                    break
            hunks_skel[h["id"]] = {
                "_range": f"-{h['leftStart']},{h['leftCount']} +{h['rightStart']},{h['rightCount']}",
                "_scope": h.get("scope", ""),
                "_preview": sample_lines,
                "tag": "",
                "summary": "",
                "impact": "",
            }
        files_skel[f["id"]] = {
            "_status": f["status"],
            "_stats": f["views"]["raw"]["stats"],
            "goal": "",
            "hunks": hunks_skel,
            "notes": [],
            "chapters": [],
        }

    return {
        "title": data["meta"].get("title", "Code Diff Review"),
        "subtitle": "",
        "verificationStatus": "待补充验证状态",
        "baselineNote": "",
        "badges": [],
        "summary": {
            "retained": [],
            "changed": [],
            "risks": [],
        },
        "files": files_skel,
    }


def cmd_extract(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).expanduser().resolve()
    if args.write_map:
        map_path = Path(args.write_map).expanduser().resolve()
        try:
            map_path.relative_to(out_dir)
            raise SystemExit("Refusing to save --write-map inside --out directory (keeps reverse map private).")
        except ValueError:
            pass

    profile, profile_source = load_local_profile(
        profile_path=args.profile,
        auto_discover=not args.no_auto_profile,
    )
    redactor = Redactor(mode=args.redact, profile=profile)

    repo_identifier = ""
    if args.pairs:
        entries, source_meta = _collect_manifest_pairs(Path(args.pairs).expanduser())
    elif args.left or args.right:
        if not (args.left and args.right):
            raise SystemExit("Both --left and --right are required in pair mode.")
        entries, source_meta = _collect_pair_entries(
            Path(args.left).expanduser(),
            Path(args.right).expanduser(),
        )
    else:
        if args.git_base == "HEAD":
            print(
                "NOTE: --git-base defaulted to HEAD (uncommitted changes only). "
                "Pass --git-base <release-tag-or-branch> to include committed changes since release.",
                file=sys.stderr,
            )
        repo = Path(args.repo).expanduser().resolve()
        entries, source_meta, repo_identifier = _collect_git_entries(
            repo=repo,
            git_base=args.git_base,
            git_head=args.git_head,
            include_untracked=not args.no_untracked,
            path_filters=args.paths or [],
        )

    allow_profile_meta = profile_allows_metadata_injection(profile, profile_source, repo_identifier)
    allow_links = (args.redact != "strict") or args.keep_links

    raw_left_ref = str(source_meta.get("leftRef", "Baseline"))
    raw_right_ref = str(source_meta.get("rightRef", "Current"))
    sanitized_source_meta = dict(source_meta)
    for meta_key in ("repoName", "leftRef", "rightRef"):
        if sanitized_source_meta.get(meta_key):
            sanitized_source_meta[meta_key] = redactor.redact_text(
                str(sanitized_source_meta[meta_key]),
                context=f"meta:{meta_key}",
            )

    title_prefix = str(profile.get("titlePrefix", "")).strip() if allow_profile_meta else ""
    default_title = (
        args.title
        or (f"{title_prefix} · Code Diff Review" if title_prefix else "")
        or f"{sanitized_source_meta.get('leftRef', 'Baseline')} → {sanitized_source_meta.get('rightRef', 'Current')}"
    )

    candidate_doc_url = args.doc_url or (profile.get("docUrl") if allow_profile_meta else "")
    doc_url = sanitize_url(candidate_doc_url) if allow_links else ""

    meta: Dict[str, Any] = {
        **sanitized_source_meta,
        "_rawLeftRef": raw_left_ref,
        "_rawRightRef": raw_right_ref,
        "title": redactor.redact_text(default_title, context="meta:title"),
        "subtitle": redactor.redact_text(args.subtitle or "", context="meta:subtitle"),
        "docUrl": doc_url,
        "generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "profileSource": profile_source,
        "keepLinks": bool(args.keep_links),
        "diffOnly": bool(args.diff_only),
    }

    file_records: List[Dict[str, Any]] = []
    patch_chunks: List[str] = []
    total_added = 0
    total_removed = 0

    for entry in entries:
        rec, patch = _build_file_record(
            entry=entry,
            redactor=redactor,
            profile=profile,
            meta=meta,
            allow_links=allow_links,
            allow_profile_meta=allow_profile_meta,
            diff_only=args.diff_only,
            max_lines=args.max_lines,
            max_bytes=args.max_bytes,
            context_lines=args.context,
        )
        file_records.append(rec)
        if patch:
            patch_chunks.append(patch)
        stats = rec["views"]["raw"]["stats"]
        total_added += stats["added"]
        total_removed += stats["removed"]

    # Remove internal-only raw ref helpers before serializing.
    meta.pop("_rawLeftRef", None)
    meta.pop("_rawRightRef", None)

    rep = redactor.report()
    meta["stats"] = {
        "files": len(file_records),
        "added": total_added,
        "removed": total_removed,
    }
    meta["redaction"] = rep
    meta["patchApplicable"] = (
        args.redact != "strict"
        and not (args.redact == "secrets" and rep["totalHits"] > 0)
        and not args.diff_only
    )

    data = {
        "schemaVersion": "1.1",
        "meta": meta,
        "summary": {"retained": [], "changed": [], "risks": []},
        "files": file_records,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "review-data.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    diff_content = "".join(patch_chunks)
    if not meta["patchApplicable"]:
        banner = f"# REDACTED DIFF ({args.redact} mode): for review only; do not git apply.\n"
        diff_content = banner + diff_content
    (out_dir / "changes.diff").write_text(diff_content, encoding="utf-8")

    skeleton = _build_annotations_skeleton(data)
    (out_dir / "annotations.skeleton.json").write_text(
        json.dumps(skeleton, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if args.write_map:
        map_path = Path(args.write_map).expanduser().resolve()
        map_path.parent.mkdir(parents=True, exist_ok=True)
        map_path.write_text(
            json.dumps(redactor.export_mapping(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(
        f"Extracted {len(file_records)} file(s) (+{total_added} -{total_removed}) -> {out_dir} "
        f"[redact={rep['mode']}, hits={rep['totalHits']}, profile={profile_source}]"
    )
    if rep["warnings"]:
        print(
            f"WARNING: {len(rep['warnings'])} potential secret pattern(s) detected in --redact=none mode!",
            file=sys.stderr,
        )
    return 0


def _clean_annotation_dict(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if not str(k).startswith("_")}


def _parse_int_field(val: Any, label: str, errors: List[str]) -> Optional[int]:
    try:
        return int(val)
    except (TypeError, ValueError):
        errors.append(f"{label} must be an integer, got {val!r}")
        return None


def _merge_and_validate_annotations(
    data: Dict[str, Any],
    annotations: Dict[str, Any],
    redactor: Optional[Redactor] = None,
) -> List[str]:
    """Merge human/agent explanations into data, redact them under active policy, and validate anchors."""
    errors: List[str] = []
    if not annotations:
        return errors

    def _clean_str(value: Any, ctx: str) -> str:
        s = str(value)
        return redactor.redact_text(s, context=ctx) if redactor else s

    meta = data["meta"]
    for field in ("title", "subtitle", "verificationStatus", "baselineNote"):
        if annotations.get(field):
            meta[field] = _clean_str(annotations[field], f"ann:{field}")

    allow_links = (meta.get("redaction", {}).get("mode") != "strict") or bool(meta.get("keepLinks"))
    if annotations.get("docUrl") and allow_links:
        safe = sanitize_url(annotations["docUrl"])
        if safe:
            meta["docUrl"] = safe

    if isinstance(annotations.get("badges"), list):
        meta["badges"] = [_clean_str(x, "ann:badge") for x in annotations["badges"] if x]

    if isinstance(annotations.get("summary"), dict):
        summary = data.setdefault("summary", {})
        for key in ("retained", "changed", "risks"):
            vals = annotations["summary"].get(key)
            if isinstance(vals, list):
                summary[key] = [_clean_str(x, f"ann:summary:{key}") for x in vals if x]

    ann_files = annotations.get("files")
    if not isinstance(ann_files, dict):
        return errors

    files_by_id = {f["id"]: f for f in data["files"]}
    files_by_path = {f["path"]: f for f in data["files"]}

    for key, raw_f_ann in ann_files.items():
        red_key = _clean_str(key, "ann:file_key")
        target = files_by_id.get(key) or files_by_path.get(key) or files_by_id.get(red_key) or files_by_path.get(red_key)
        if not target:
            errors.append(f"Annotation references unknown file: {key}")
            continue
        f_ann = _clean_annotation_dict(raw_f_ann)
        if f_ann.get("title"):
            target["title"] = _clean_str(f_ann["title"], f"ann:{key}:title")
        if f_ann.get("goal"):
            target["goal"] = _clean_str(f_ann["goal"], f"ann:{key}:goal")
        if isinstance(f_ann.get("io"), dict):
            target["io"] = {
                "input": _clean_str(f_ann["io"].get("input", ""), f"ann:{key}:io.input"),
                "output": _clean_str(f_ann["io"].get("output", ""), f"ann:{key}:io.output"),
            }

        valid_hunks = {h["id"] for h in target["views"]["raw"]["hunks"]}
        merged_hunks: Dict[str, Dict[str, str]] = {}
        if isinstance(f_ann.get("hunks"), dict):
            for hid, raw_h in f_ann["hunks"].items():
                h_clean = _clean_annotation_dict(raw_h)
                if not any(h_clean.get(k) for k in ("summary", "impact", "attention", "tag")):
                    continue
                if hid not in valid_hunks:
                    errors.append(f"File '{key}' references unknown hunkId '{hid}'")
                    continue
                merged_hunks[hid] = {
                    "tag": _clean_str(h_clean.get("tag", ""), f"ann:{key}:{hid}:tag"),
                    "summary": _clean_str(h_clean.get("summary", ""), f"ann:{key}:{hid}:summary"),
                    "impact": _clean_str(h_clean.get("impact", ""), f"ann:{key}:{hid}:impact"),
                    "attention": _clean_str(h_clean.get("attention", ""), f"ann:{key}:{hid}:attention"),
                }
        target["hunkNotes"] = merged_hunks

        validated_notes: List[Dict[str, Any]] = []
        if isinstance(f_ann.get("notes"), list):
            for idx, note in enumerate(f_ann["notes"]):
                if not isinstance(note, dict) or not note.get("text"):
                    continue
                side = str(note.get("side", "right"))
                if side not in ("left", "right"):
                    errors.append(f"File '{key}' note[{idx}] has invalid side '{side}'")
                    continue
                line_num = _parse_int_field(note.get("line"), f"File '{key}' note[{idx}].line", errors)
                if line_num is None:
                    continue
                max_len = len(target["source"][side])
                if max_len == 0 or not (1 <= line_num <= max_len):
                    errors.append(
                        f"File '{key}' note[{idx}] line {line_num} out of range for {side} (available: 1..{max_len})"
                    )
                    continue
                end_raw = note.get("endLine", line_num)
                end_line = _parse_int_field(end_raw, f"File '{key}' note[{idx}].endLine", errors)
                if end_line is None:
                    continue
                validated_notes.append(
                    {
                        "side": side,
                        "line": line_num,
                        "endLine": max(line_num, min(end_line, max_len)),
                        "tag": _clean_str(note.get("tag", ""), f"ann:{key}:note:{idx}:tag"),
                        "text": _clean_str(note["text"], f"ann:{key}:note:{idx}:text"),
                    }
                )
        target["notes"] = validated_notes

        validated_chapters: List[Dict[str, Any]] = []
        if isinstance(f_ann.get("chapters"), list):
            right_len = len(target["source"]["right"])
            for idx, ch in enumerate(f_ann["chapters"]):
                if not isinstance(ch, dict) or not ch.get("title"):
                    continue
                start = _parse_int_field(ch.get("start"), f"File '{key}' chapter[{idx}].start", errors)
                end = _parse_int_field(ch.get("end", start), f"File '{key}' chapter[{idx}].end", errors)
                if start is None or end is None:
                    continue
                if right_len == 0 or not (1 <= start <= end <= right_len):
                    errors.append(
                        f"File '{key}' chapter[{idx}] range {start}..{end} out of range (available: 1..{right_len})"
                    )
                    continue
                validated_chapters.append(
                    {
                        "title": _clean_str(ch["title"], f"ann:{key}:ch:{idx}:title"),
                        "start": start,
                        "end": end,
                        "logic": _clean_str(ch.get("logic", ""), f"ann:{key}:ch:{idx}:logic"),
                        "output": _clean_str(ch.get("output", ""), f"ann:{key}:ch:{idx}:output"),
                        "attention": _clean_str(ch.get("attention", ""), f"ann:{key}:ch:{idx}:attention"),
                    }
                )
        target["chapters"] = validated_chapters

    return errors


def _escape_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _compute_inline_script_csp_hash(template_html: str) -> str:
    """Compute exact SHA-256 CSP source hash for the executable <script> block."""
    m = re.search(r"<script>(.*?)</script>", template_html, re.DOTALL)
    if not m:
        raise RuntimeError("Template missing executable inline <script> block")
    digest = hashlib.sha256(m.group(1).encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def cmd_render(args: argparse.Namespace) -> int:
    data_path = Path(args.data).expanduser().resolve()
    data = json.loads(data_path.read_text(encoding="utf-8"))

    red_mode = data.get("meta", {}).get("redaction", {}).get("mode", "secrets")
    redactor: Optional[Redactor] = None
    if red_mode in ("secrets", "strict"):
        profile, _ = load_local_profile(
            profile_path=args.profile,
            auto_discover=not args.no_auto_profile,
        )
        redactor = Redactor(mode=red_mode, profile=profile)

    annotations: Dict[str, Any] = {}
    if args.annotations:
        ann_path = Path(args.annotations).expanduser().resolve()
        if not ann_path.exists():
            raise FileNotFoundError(f"Annotations file not found: {ann_path}")
        annotations = json.loads(ann_path.read_text(encoding="utf-8"))

    errors = _merge_and_validate_annotations(data, annotations, redactor=redactor)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if redactor is not None:
        ann_rep = redactor.report()
        if ann_rep["totalHits"] > 0:
            meta_red = data.setdefault("meta", {}).setdefault("redaction", {"mode": red_mode, "totalHits": 0, "hitsByRule": {}})
            meta_red["totalHits"] = int(meta_red.get("totalHits", 0)) + ann_rep["totalHits"]
            by_rule = meta_red.setdefault("hitsByRule", {})
            for r_name, cnt in ann_rep["hitsByRule"].items():
                by_rule[r_name] = int(by_rule.get(r_name, 0)) + cnt

    template_path = Path(args.template).expanduser().resolve() if args.template else DEFAULT_TEMPLATE
    template = template_path.read_text(encoding="utf-8")
    if "__SNAPSHOT__" not in template:
        raise RuntimeError(f"Template missing __SNAPSHOT__ placeholder: {template_path}")

    script_hash = _compute_inline_script_csp_hash(template)
    payload = _escape_json_for_script(data)
    html_title = data["meta"].get("title", "Code Diff Review")
    safe_title = (
        html_title.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )

    # Single-pass replacement guarantees title text containing __SNAPSHOT__ cannot trigger secondary substitution.
    replacements = {
        "__TITLE__": safe_title,
        "__SNAPSHOT__": payload,
        "__SCRIPT_HASH__": script_hash,
    }
    rendered = re.sub(
        r"__TITLE__|__SNAPSHOT__|__SCRIPT_HASH__",
        lambda m: replacements[m.group(0)],
        template,
    )

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
    print(f"Rendered {out_path} ({out_path.stat().st_size:,} bytes)")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    html_path = Path(args.html).expanduser().resolve()
    html = html_path.read_text(encoding="utf-8")
    errors: List[str] = []

    snap_re = re.compile(
        r"""<script[^>]*id=["']review-snapshot["'][^>]*>(.*?)</script>""",
        re.DOTALL,
    )
    snap_match = snap_re.search(html)
    # Strip embedded JSON before scanning HTML shell for placeholders or external tags (avoids self-review false positives).
    html_shell = snap_re.sub('<script id="review-snapshot"></script>', html) if snap_match else html

    csp_match = re.search(
        r"""<meta\s+http-equiv=["']Content-Security-Policy["'][^>]*content=(?:"([^"]+)"|'([^']+)')""",
        html_shell,
        re.IGNORECASE,
    )
    if not csp_match:
        errors.append("Missing <meta http-equiv='Content-Security-Policy'> tag.")
    else:
        csp_val = csp_match.group(1) or csp_match.group(2) or ""
        if "default-src 'none'" not in csp_val or "connect-src 'none'" not in csp_val:
            errors.append("CSP policy must enforce default-src 'none' and connect-src 'none'.")
        if re.search(r"script-src[^;]*'unsafe-inline'", csp_val):
            errors.append("CSP script-src must use a SHA-256 hash instead of 'unsafe-inline'.")
        if "__SCRIPT_HASH__" in csp_val:
            errors.append("Unreplaced __SCRIPT_HASH__ placeholder in CSP.")

    if snap_match and snap_match.group(1).strip() == "__SNAPSHOT__":
        errors.append("Unreplaced __SNAPSHOT__ placeholder in script#review-snapshot.")
    if re.search(r"""<(?:script|img|iframe|video|audio|source|embed|object)\b[^>]*\b(?:src|data)\s*=\s*["'](?:https?:)?//""", html_shell, re.IGNORECASE):
        errors.append("External resource URL detected in offline HTML shell.")
    if re.search(r"""<link\b[^>]*\bhref\s*=\s*["'](?:https?:)?//""", html_shell, re.IGNORECASE):
        errors.append("External stylesheet/link href detected in offline HTML shell.")
    if re.search(r"""url\(\s*["']?(?:https?:)?//""", html_shell, re.IGNORECASE):
        errors.append("External CSS url() detected in offline HTML shell.")

    data = None
    if not snap_match:
        errors.append("Missing embedded JSON script#review-snapshot.")
    else:
        try:
            data = json.loads(snap_match.group(1))
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid embedded JSON payload: {exc}")

    # Load optional profile so strict verify also enforces profile internalDomains & literalTerms.
    profile: Dict[str, Any] = {}
    if args.profile or not args.no_auto_profile:
        try:
            profile, _ = load_local_profile(
                profile_path=args.profile,
                auto_discover=not args.no_auto_profile,
            )
        except (FileNotFoundError, ValueError) as exc:
            errors.append(str(exc))

    diff_text = ""
    if args.diff:
        diff_text = Path(args.diff).expanduser().resolve().read_text(encoding="utf-8")

    if data is not None:
        meta = data.get("meta", {})
        red_mode = meta.get("redaction", {}).get("mode", "none")

        if red_mode == "strict" and not meta.get("keepLinks"):
            if meta.get("docUrl"):
                errors.append("Strict redaction HTML still contains meta.docUrl.")
            for f in data.get("files", []):
                if f.get("leftUrl") or f.get("rightUrl"):
                    errors.append(f"Strict redaction HTML still contains URLs for {f['path']}.")

        # Re-scan serialized JSON payload (sources + meta + annotations) and diff for policy leaks.
        forbid_list = list(args.forbid or [])
        internal_domains: List[str] = []
        if red_mode == "strict" and isinstance(profile.get("redaction"), dict):
            red_cfg = profile["redaction"]
            internal_domains = [str(x) for x in red_cfg.get("internalDomains", []) if x]
            for item in red_cfg.get("literalTerms", []):
                term = item if isinstance(item, str) else item.get("term") if isinstance(item, dict) else ""
                if term:
                    forbid_list.append(str(term))

        if red_mode in ("secrets", "strict") or forbid_list:
            payload_text = json.dumps(data, ensure_ascii=False)
            for hit in scan_text_for_leaks(
                payload_text,
                mode=red_mode,
                forbid_terms=forbid_list,
                internal_domains=internal_domains,
            ):
                errors.append(f"Residual leak in HTML snapshot [{hit['rule']}]: {hit['snippet']}")
            if diff_text:
                for hit in scan_text_for_leaks(
                    diff_text,
                    mode=red_mode,
                    forbid_terms=forbid_list,
                    internal_domains=internal_domains,
                ):
                    errors.append(f"Residual leak in changes.diff [{hit['rule']}]: {hit['snippet']}")

        # Check hashes, anchors, and diff correspondence.
        for f in data.get("files", []):
            status = f.get("status")
            if status != "A" and not f.get("leftHash"):
                errors.append(f"Missing leftHash for {f['path']}")
            if status != "D" and not f.get("rightHash"):
                errors.append(f"Missing rightHash for {f['path']}")

            valid_hunks = {h["id"] for h in f.get("views", {}).get("raw", {}).get("hunks", [])}
            for hid in (f.get("hunkNotes") or {}).keys():
                if hid not in valid_hunks:
                    errors.append(f"Invalid hunkNote anchor {f['path']}:{hid}")

            for note in f.get("notes") or []:
                side = note.get("side", "right")
                src_len = len(f.get("source", {}).get(side, []))
                if src_len == 0 or not (1 <= int(note.get("line", 0)) <= src_len):
                    errors.append(f"Out-of-range note anchor in {f['path']} ({side} len={src_len})")

            right_len = len(f.get("source", {}).get("right", []))
            for ch in f.get("chapters") or []:
                s, e = int(ch.get("start", 0)), int(ch.get("end", 0))
                if right_len == 0 or not (1 <= s <= e <= right_len):
                    errors.append(f"Out-of-range chapter anchor in {f['path']} ({s}..{e}, len={right_len})")

        if args.diff:
            diff_lines = diff_text.splitlines()
            diff_git_headers = {ln for ln in diff_lines if ln.startswith("diff --git ")}
            for f in data.get("files", []):
                expected_hdr = f"diff --git a/{f.get('oldPath') or f['path']} b/{f['path']}"
                stats = f["views"]["raw"]["stats"]
                has_any_change = (
                    stats["added"] + stats["removed"] > 0
                    or f["status"] in ("A", "D", "R")
                    or bool(f.get("metaChanges"))
                    or f.get("isBinary")
                )
                if has_any_change and expected_hdr not in diff_git_headers:
                    errors.append(f"Changed file header missing from changes.diff: {expected_hdr}")

            # Verify patch format cleanliness (no stray prose outside valid diff prefixes).
            valid_prefixes = (
                "diff --git ",
                "new file mode ",
                "deleted file mode ",
                "old mode ",
                "new mode ",
                "rename from ",
                "rename to ",
                "Binary files ",
                "--- ",
                "+++ ",
                "@@ ",
                " ",
                "+",
                "-",
                "\\",
                "# REDACTED DIFF ",
            )
            for idx, ln in enumerate(diff_lines, start=1):
                if ln and not ln.startswith(valid_prefixes):
                    errors.append(f"Non-patch line in changes.diff:{idx}: {ln[:60]}")
                    break

    if errors:
        for err in errors[:30]:
            print(f"VERIFY FAIL: {err}", file=sys.stderr)
        return 1

    print(f"VERIFY PASS: {html_path.name} ({len(data.get('files', []))} files, strict CSP + policy verified)")
    return 0


def cmd_audit_package(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve() if args.root else SKILL_ROOT
    findings, ignored_count = scan_package_for_leaks(
        root,
        forbid_terms=args.forbid,
        strict_all=args.strict_all,
    )
    if findings:
        print(f"AUDIT FAIL: {len(findings)} potential leak(s) found in {root}:", file=sys.stderr)
        for item in findings[:40]:
            print(
                f"  - {item['file']}:{item['line']} [{item['rule']}] {item['snippet']}",
                file=sys.stderr,
            )
        return 1
    note = f" ({ignored_count} test-fixture line(s) marked audit:ignore)" if ignored_count else ""
    print(f"AUDIT PASS: {root} is clean (0 leaks found){note}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate self-contained offline code-diff review HTML + unified patch."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Extract snapshots, unified diff, and annotation skeleton.")
    p_ext.add_argument("--repo", default=".", help="Git repository path (default: .)")
    p_ext.add_argument("--git-base", default="HEAD", help="Git baseline ref/tag/commit (default: HEAD)")
    p_ext.add_argument(
        "--git-head",
        default="WORKTREE",
        help="Git target ref or WORKTREE for committed+staged+unstaged+untracked (default: WORKTREE)",
    )
    p_ext.add_argument("--no-untracked", action="store_true", help="Exclude untracked files in WORKTREE mode")
    p_ext.add_argument("--paths", nargs="*", help="Optional path filters for git mode")
    p_ext.add_argument("--left", help="Baseline file or directory (pair mode)")
    p_ext.add_argument("--right", help="Current file or directory (pair mode)")
    p_ext.add_argument("--pairs", help="JSON manifest of custom file pairs (manifest mode)")
    p_ext.add_argument("--out", required=True, help="Output directory")
    p_ext.add_argument("--title", default="", help="Optional review page title")
    p_ext.add_argument("--subtitle", default="", help="Optional review subtitle")
    p_ext.add_argument("--doc-url", default="", help="Optional external documentation URL")
    p_ext.add_argument("--profile", default=None, help="Path to local private profile JSON")
    p_ext.add_argument("--no-auto-profile", action="store_true", help="Disable env and ~/.config auto profile lookup")
    p_ext.add_argument(
        "--redact",
        choices=("none", "secrets", "strict"),
        default="secrets",
        help="Redaction tier (default: secrets)",
    )
    p_ext.add_argument("--keep-links", action="store_true", help="Keep external links even in strict mode")
    p_ext.add_argument("--diff-only", action="store_true", help="Omit unchanged source lines outside hunks (smaller/stricter)")
    p_ext.add_argument("--write-map", default="", help="Optional local-only path (outside --out) to save redaction map")
    p_ext.add_argument("--context", type=int, default=3, help="Context lines per hunk (default: 3)")
    p_ext.add_argument("--max-lines", type=int, default=5000, help="Max lines per file for inline render")
    p_ext.add_argument("--max-bytes", type=int, default=524288, help="Max bytes per file for inline render")
    p_ext.set_defaults(func=cmd_extract)

    p_ren = sub.add_parser("render", help="Render self-contained offline HTML from extracted data + annotations.")
    p_ren.add_argument("--data", required=True, help="Path to review-data.json")
    p_ren.add_argument("--annotations", default="", help="Optional path to annotations.json")
    p_ren.add_argument("--profile", default=None, help="Local profile JSON used to redact annotations")
    p_ren.add_argument("--no-auto-profile", action="store_true", help="Disable env and ~/.config auto profile lookup")
    p_ren.add_argument("--template", default="", help="Optional custom HTML template")
    p_ren.add_argument("--out", required=True, help="Output HTML file path")
    p_ren.set_defaults(func=cmd_render)

    p_ver = sub.add_parser("verify", help="Verify offline HTML & diff integrity and redaction policy.")
    p_ver.add_argument("--html", required=True, help="Path to changes-review.html")
    p_ver.add_argument("--diff", default="", help="Optional path to changes.diff")
    p_ver.add_argument("--profile", default=None, help="Optional profile JSON to verify strict terms/domains")
    p_ver.add_argument("--no-auto-profile", action="store_true", help="Disable env and ~/.config auto profile lookup")
    p_ver.add_argument("--forbid", nargs="*", help="Forbidden strings that must not appear")
    p_ver.set_defaults(func=cmd_verify)

    p_aud = sub.add_parser("audit-package", help="Audit skill package for OSS publication readiness.")
    p_aud.add_argument("--root", default="", help="Package root directory (default: skill root)")
    p_aud.add_argument("--forbid", nargs="*", help="Additional forbidden terms to check")
    p_aud.add_argument("--strict-all", action="store_true", help="Do not skip tests/ lines marked audit:ignore")
    p_aud.set_defaults(func=cmd_audit_package)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
