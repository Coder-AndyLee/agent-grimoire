"""Unit and end-to-end tests for code-diff-review (Python 3.9+ stdlib only)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _j(*parts: str) -> str:
    """Assemble synthetic test vectors at runtime so static secret scanners stay clean."""
    return "".join(parts)


class TestRedactionEngine(unittest.TestCase):
    def test_secrets_mode_covers_json_yaml_env_uri_pem_and_home_paths(self) -> None:
        from redaction import Redactor

        redactor = Redactor(mode="secrets")
        home_root = _j("/", "Users", "/", "alice")
        pem_hdr = _j("-----", "BEGIN RSA PRIVATE KEY", "-----")
        pem_ftr = _j("-----", "END RSA PRIVATE KEY", "-----")
        dsn_host = _j("db.", "example.com")
        sample = "\n".join(
            [
                _j('{"pass', 'word": "JsonSecretValue99", "db_pass', 'word": "DbSecret99"}'),
                _j("api_", "token", ": YamlSecretToken99"),
                _j("ACCESS_", "TOKEN", "=EnvSecretToken88"),
                _j('AUTH = "Bear', 'er AbCdEfGh1234567890+/="'),
                _j('DSN = "postgres://admin:', "p@ss/w0rd@", dsn_host, ':5432/app"'),
                _j('HOME_NO_SLASH = "', home_root, '"'),
                _j('HOME_WITH_SLASH = "', home_root, '/workspace/demo"'),
                pem_hdr,
                "MIIEowIBAAKCAQEAline1",
                "line2",
                pem_ftr,
                'SAFE_VALUE = "hello_world"',
                "",
            ]
        )
        out = redactor.redact_text(sample, context="app.py")
        # Multi-line PEM redaction must preserve exact line count so diff line numbers never drift.
        self.assertEqual(len(out.splitlines()), len(sample.splitlines()))
        for secret in [
            "JsonSecretValue99",
            "DbSecret99",
            "YamlSecretToken99",
            "EnvSecretToken88",
            "AbCdEfGh1234567890+/=",
            "p@ss/w0rd",
            home_root,
            "MIIEowIBAAKCAQEAline1",
        ]:
            self.assertNotIn(secret, out)
        self.assertIn('HOME_NO_SLASH = "<HOME>"', out)
        self.assertIn('HOME_WITH_SLASH = "<HOME>/workspace/demo"', out)
        self.assertIn('SAFE_VALUE = "hello_world"', out)
        self.assertGreaterEqual(redactor.report()["totalHits"], 8)

    def test_strict_mode_order_allowlist_subdomains_and_case_insensitivity(self) -> None:
        from redaction import Redactor

        dom = _j("acme.", "in", "ternal")
        owner_email = _j("alice", "@", dom)
        sso_host = _j("sso.", dom)
        api_host = _j("api.", dom)
        priv_ip = _j("10.", "20.", "30.", "40")
        hdfs_uri = _j("hd", "fs://cluster-a/user/alice/data")

        profile = {
            "redaction": {
                "internalDomains": [dom],
                "literalTerms": [
                    {"term": "Acme", "alias": "CORP_A"},
                    {"term": "ProjectApollo", "alias": "PROJECT_A"},
                ],
                "regexRules": [
                    {"name": "ticket", "pattern": r"\bTICKET-\d{4,}\b", "prefix": "TICKET"}
                ],
                "allowlist": ["github.com"],
            }
        }
        redactor = Redactor(mode="strict", profile=profile)
        sso_url = _j("https://", sso_host, "/login?redirect=https://github.com/org/repo")
        left = "\n".join(
            [
                f"-- owner: {owner_email}",
                f"-- sso: {sso_url}",
                f"-- host: {api_host} and {priv_ip}",
                "-- ticket: TICKET-90812 for projectapollo",
                "SELECT * FROM analytics_dw.dwd_orders_di;",
                f"PATH = '{hdfs_uri}'",
                "PUBLIC = 'https://github.com/org/repo'",
                "",
            ]
        )
        right = "\n".join(
            [
                f"-- owner: {owner_email}",
                f"-- sso: {sso_url}",
                f"-- host: {api_host} and {priv_ip}",
                "-- ticket: TICKET-90812 for PROJECTAPOLLO",
                "SELECT id FROM analytics_dw.dwd_orders_di WHERE active = 1;",
                f"PATH = '{hdfs_uri}'",
                "PUBLIC = 'https://github.com/org/repo'",
                "",
            ]
        )
        red_left = redactor.redact_text(left, context="left.sql")
        red_right = redactor.redact_text(right, context="right.sql")

        for forbidden in [
            owner_email,
            sso_host,
            api_host,
            priv_ip,
            "TICKET-90812",
            "projectapollo",
            "PROJECTAPOLLO",
            "dwd_orders_di",
            "cluster-a",
        ]:
            self.assertNotIn(forbidden, red_left)
            self.assertNotIn(forbidden, red_right)

        # Identical lines (including case-insensitive literal) stay identical across sides.
        self.assertEqual(red_left.splitlines()[:4], red_right.splitlines()[:4])
        self.assertEqual(red_left.splitlines()[5], red_right.splitlines()[5])
        # Real github.com URL stays intact, while internal SSO URL redirecting to github.com WAS masked.
        self.assertIn("https://github.com/org/repo", red_left)
        self.assertNotIn("/login?redirect=", red_left)

    def test_none_mode_warns_without_mutating_text(self) -> None:
        from redaction import Redactor

        redactor = Redactor(mode="none")
        sample = _j('pass', 'word = "SuperSecretValue123!"\n')
        out = redactor.redact_text(sample, context="cfg.py")
        self.assertEqual(out, sample)
        self.assertGreaterEqual(len(redactor.report()["warnings"]), 1)


class TestDiffEngine(unittest.TestCase):
    def test_token_inline_diff_utf16_offsets_with_emoji(self) -> None:
        from diff_engine import inline_token_diff, segments_to_changed_ranges

        # Emoji "🚀" is 1 Python code point but 2 UTF-16 code units in JS.
        left = 'msg = "🚀 alpha" + stable + gamma'
        right = 'msg = "🚀 alpha_v2" + stable + gamma_v2'
        left_segs, right_segs = inline_token_diff(left, right)
        right_ranges = segments_to_changed_ranges(right_segs)

        utf16_units = right.encode("utf-16-le")
        extracted = [
            utf16_units[s * 2 : e * 2].decode("utf-16-le")
            for s, e in right_ranges
        ]
        self.assertEqual(extracted, ["alpha_v2", "gamma_v2"])

    def test_unbalanced_replace_pairs_only_similar_lines(self) -> None:
        from diff_engine import pair_replace_block

        left_lines = ["def old_removed_helper():", "    total = price * count"]
        right_lines = [
            "# brand new comment block",
            "import math",
            "    total = price * count * tax_rate",
            "return total",
        ]
        paired = pair_replace_block(left_lines, right_lines, left_start=10, right_start=20)
        replaces = [row for row in paired if row["kind"] == "replace"]
        self.assertEqual(len(replaces), 1)
        self.assertEqual(replaces[0]["leftLine"], 11)
        self.assertEqual(replaces[0]["rightLine"], 22)
        self.assertFalse(replaces[0].get("leftMarks"))
        self.assertTrue(replaces[0].get("rightMarks"))

    def test_scope_anchors_on_first_changed_line_not_previous_function(self) -> None:
        from diff_engine import build_file_diff_views

        left = [
            "def prev_fn():",
            "    return 1",
            "",
            "def target_fn():",
            "    return 2",
        ]
        right = [
            "def prev_fn():",
            "    return 1",
            "",
            "def target_fn():",
            "    return 200",
        ]
        views = build_file_diff_views(left, right, ext="py")
        self.assertEqual(views["raw"]["hunks"][0]["scope"], "target_fn")

    def test_python_ast_logic_view_and_symbols(self) -> None:
        from diff_engine import build_file_diff_views, extract_python_symbols

        left = (
            "# old comment\n"
            "def unchanged(a, b):\n"
            "    return a + b\n\n"
            "def modified(x):\n"
            "    return x * 2\n\n"
            "def removed_fn():\n"
            "    return 0\n"
        )
        right = (
            "# updated comment only\n"
            "def unchanged(a, b):\n"
            "    # inside comment\n"
            "    return a + b\n\n"
            "def modified(x):\n"
            "    return x * 3\n\n"
            "def brand_new():\n"
            "    return 42\n"
        )
        views = build_file_diff_views(left.splitlines(), right.splitlines(), ext="py")
        self.assertLess(views["logic"]["stats"]["added"], views["raw"]["stats"]["added"])
        by_name = {s["name"]: s for s in extract_python_symbols(left, right)}
        self.assertEqual(by_name["unchanged"]["status"], "unchanged")
        self.assertEqual(by_name["modified"]["status"], "modified")
        self.assertEqual(by_name["brand_new"]["status"], "added")
        self.assertEqual(by_name["removed_fn"]["status"], "deleted")

    def test_unified_diff_no_newline_passes_git_apply_check(self) -> None:
        from diff_engine import build_unified_diff

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            (repo / "noeol.txt").write_bytes(b"line1\nline2_no_nl")
            patch = build_unified_diff(
                old_path="noeol.txt",
                new_path="noeol.txt",
                left_lines=["line1", "line2_no_nl"],
                right_lines=["line1", "line2_changed"],
                status="M",
                left_raw="line1\nline2_no_nl",
                right_raw="line1\nline2_changed",
            )
            self.assertIn("\\ No newline at end of file", patch)
            (repo / "test.diff").write_text(patch, encoding="utf-8")
            chk = subprocess.run(["git", "apply", "--check", "test.diff"], cwd=repo, capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)


class TestBuildReviewCLI(unittest.TestCase):
    def _run_cli(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(SCRIPTS_DIR / "build_review.py"), *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)

    def test_strict_redacts_paths_meta_diff_headers_and_annotations(self) -> None:
        priv_dom = _j("priv.", "acme.example.com")
        priv_base = _j("https://", priv_dom)
        reviewer_email = _j("alice", "@", priv_dom)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left_dir = root / "old_InternalCodename"
            right_dir = root / "new_InternalCodename"
            out_dir = root / "out"
            left_dir.mkdir()
            right_dir.mkdir()

            (left_dir / "InternalCodename_app.py").write_text(
                f'ENDPOINT = "{priv_base}/api"\n'
                'TPL = "__SNAPSHOT__"\n'
                'def calc(x):\n'
                '    return x + 1\n',
                encoding="utf-8",
            )
            (right_dir / "InternalCodename_app.py").write_text(
                f'ENDPOINT = "{priv_base}/api"\n'
                'TPL = "__SNAPSHOT__"\n'
                'def calc(x):\n'
                '    return x + 2\n',
                encoding="utf-8",
            )

            profile_path = root / "custom-profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "titlePrefix": "InternalCodenameReview",
                        "docUrl": f"{priv_base}/doc/99",
                        "linkTemplates": {"rightUrl": f"{priv_base}/repo/{{path}}"},
                        "redaction": {
                            "internalDomains": [priv_dom],
                            "literalTerms": [{"term": "InternalCodename", "alias": "PROJ_X"}],
                        },
                    }
                ),
                encoding="utf-8",
            )

            res = self._run_cli(
                "extract",
                "--left", str(left_dir),
                "--right", str(right_dir),
                "--doc-url", f"{priv_base}/explicit-doc",
                "--profile", str(profile_path),
                "--redact", "strict",
                "--no-auto-profile",
                "--out", str(out_dir),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            data_text = (out_dir / "review-data.json").read_text(encoding="utf-8")
            diff_text = (out_dir / "changes.diff").read_text(encoding="utf-8")
            for text in (data_text, diff_text):
                self.assertNotIn("InternalCodename", text)
                self.assertNotIn(priv_dom, text)
                self.assertNotIn("custom-profile", text)

            ann_path = out_dir / "annotations.json"
            ann_path.write_text(
                json.dumps(
                    {
                        "title": "Review __SNAPSHOT__ for InternalCodename",
                        "verificationStatus": f"Checked by {reviewer_email}",
                        "files": {
                            "PROJ_X_app.py": {
                                "goal": "Update InternalCodename offset",
                                "hunks": {"h0": {"tag": "Fix", "summary": "InternalCodename +1 -> +2"}},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            res_ren = self._run_cli(
                "render",
                "--data", str(out_dir / "review-data.json"),
                "--annotations", str(ann_path),
                "--profile", str(profile_path),
                "--no-auto-profile",
                "--out", str(out_dir / "changes-review.html"),
            )
            self.assertEqual(res_ren.returncode, 0, msg=res_ren.stderr + res_ren.stdout)

            html = (out_dir / "changes-review.html").read_text(encoding="utf-8")
            self.assertNotIn("InternalCodename", html)
            self.assertNotIn(priv_dom, html)
            self.assertIn("<title>Review __SNAPSHOT__ for PROJ_X</title>", html)
            self.assertIn("script-src 'sha256-", html)
            self.assertNotIn("script-src 'unsafe-inline'", html)

            res_ver = self._run_cli(
                "verify",
                "--html", str(out_dir / "changes-review.html"),
                "--diff", str(out_dir / "changes.diff"),
                "--profile", str(profile_path),
                "--no-auto-profile",
            )
            self.assertEqual(res_ver.returncode, 0, msg=res_ver.stderr + res_ver.stdout)

    def test_auto_profile_does_not_leak_private_links_into_unrelated_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left_f = root / "a.py"
            right_f = root / "b.py"
            out_dir = root / "out"
            left_f.write_text("x = 1\n", encoding="utf-8")
            right_f.write_text("x = 2\n", encoding="utf-8")

            profile_path = root / "user-auto-profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "repoMatch": "only-this-private-repo",
                        "titlePrefix": "PrivateTitle",
                        "docUrl": "https://wiki.example.com/spec",
                        "linkTemplates": {"rightUrl": "https://git.example.com/blob/{path}"},
                    }
                ),
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["CODE_DIFF_REVIEW_PROFILE"] = str(profile_path)
            res = self._run_cli(
                "extract", "--left", str(left_f), "--right", str(right_f),
                "--redact", "secrets", "--out", str(out_dir),
                env=env,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            data = json.loads((out_dir / "review-data.json").read_text(encoding="utf-8"))
            self.assertEqual(data["meta"]["profileSource"], "env")
            self.assertEqual(data["meta"]["docUrl"], "")
            self.assertNotIn("PrivateTitle", data["meta"]["title"])
            self.assertEqual(data["files"][0]["rightUrl"], "")

    def test_git_subdir_symlinks_modes_crlf_and_unborn_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside_secret.txt"
            outside.write_text("HOST_OUTSIDE_SECRET_CONTENT\n", encoding="utf-8")

            empty_repo = root / "empty_repo"
            empty_repo.mkdir()
            subprocess.run(["git", "init"], cwd=empty_repo, check=True, capture_output=True)
            (empty_repo / "first.py").write_text("a = 1\n", encoding="utf-8")
            out_empty = root / "out_empty"
            res_empty = self._run_cli(
                "extract", "--repo", str(empty_repo), "--out", str(out_empty), "--no-auto-profile"
            )
            self.assertEqual(res_empty.returncode, 0, msg=res_empty.stderr)
            empty_data = json.loads((out_empty / "review-data.json").read_text(encoding="utf-8"))
            self.assertEqual(empty_data["files"][0]["path"], "first.py")

            repo = root / "repo"
            sub = repo / "sub"
            sub.mkdir(parents=True)

            def git(*args: str) -> None:
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

            git("init")
            git("config", "user.email", _j("dev", "@example.com"))
            git("config", "user.name", "Dev Example")

            (sub / "mod.py").write_text("val = 1\n", encoding="utf-8")
            (sub / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
            (sub / "crlf.txt").write_bytes(b"alpha\nbeta\n")
            git("add", ".")
            git("commit", "-m", "init")
            git("tag", "v1")

            (sub / "mod.py").write_text("val = 2\n", encoding="utf-8")
            os.chmod(sub / "run.sh", stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
            (sub / "crlf.txt").write_bytes(b"alpha\r\nbeta\r\n")
            (sub / "empty_new.txt").write_text("", encoding="utf-8")
            os.symlink(str(outside), str(sub / "leak_link.txt"))

            out_sub = root / "out_sub"
            res_sub = self._run_cli(
                "extract", "--repo", str(sub), "--git-base", "v1", "--git-head", "WORKTREE",
                "--out", str(out_sub), "--no-auto-profile",
            )
            self.assertEqual(res_sub.returncode, 0, msg=res_sub.stderr)
            sub_data = json.loads((out_sub / "review-data.json").read_text(encoding="utf-8"))
            by_path = {f["path"]: f for f in sub_data["files"]}

            self.assertEqual(by_path["sub/mod.py"]["source"]["right"], ["val = 2"])
            self.assertNotIn("HOST_OUTSIDE_SECRET_CONTENT", (out_sub / "review-data.json").read_text(encoding="utf-8"))
            self.assertTrue(by_path["sub/leak_link.txt"]["isSymlink"])
            diff_txt = (out_sub / "changes.diff").read_text(encoding="utf-8")
            self.assertIn("new mode 100755", diff_txt)
            self.assertIn("diff --git a/sub/empty_new.txt b/sub/empty_new.txt", diff_txt)
            self.assertIn("diff --git a/sub/crlf.txt b/sub/crlf.txt", diff_txt)

    def test_render_rejects_invalid_anchors_empty_sides_and_manifest_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "bad_pairs.json"
            manifest.write_text(json.dumps({"pairs": [{"left": "missing.py", "right": "also_missing.py"}]}))
            res_bad_p = self._run_cli(
                "extract", "--pairs", str(manifest), "--out", str(root / "o1"), "--no-auto-profile"
            )
            self.assertNotEqual(res_bad_p.returncode, 0)

            l_dir = root / "ld"
            r_dir = root / "rd"
            l_dir.mkdir()
            r_dir.mkdir()
            (r_dir / "added.py").write_text("x = 1\n", encoding="utf-8")
            out_dir = root / "o2"
            res = self._run_cli(
                "extract", "--left", str(l_dir), "--right", str(r_dir), "--out", str(out_dir), "--no-auto-profile"
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)

            bad_ann = root / "bad_ann.json"
            bad_ann.write_text(
                json.dumps({"files": {"added.py": {"notes": [{"side": "left", "line": 1, "text": "Bad"}]}}})
            )
            res_ren = self._run_cli(
                "render", "--data", str(out_dir / "review-data.json"),
                "--annotations", str(bad_ann), "--out", str(out_dir / "out.html"), "--no-auto-profile",
            )
            self.assertNotEqual(res_ren.returncode, 0)

    def test_diff_only_and_write_map_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            l_f = root / "a.py"
            r_f = root / "b.py"
            l_f.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 30)) + "\n", encoding="utf-8")
            r_f.write_text(
                "\n".join(f"line_{i} = {i if i != 15 else 999}" for i in range(1, 30)) + "\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            res_guard = self._run_cli(
                "extract", "--left", str(l_f), "--right", str(r_f),
                "--out", str(out_dir), "--write-map", str(out_dir / "map.json"), "--no-auto-profile",
            )
            self.assertNotEqual(res_guard.returncode, 0)

            res_do = self._run_cli(
                "extract", "--left", str(l_f), "--right", str(r_f),
                "--diff-only", "--out", str(out_dir), "--no-auto-profile",
            )
            self.assertEqual(res_do.returncode, 0, msg=res_do.stderr)
            data = json.loads((out_dir / "review-data.json").read_text(encoding="utf-8"))
            self.assertEqual(data["files"][0]["source"]["right"][0], "")
            self.assertEqual(data["files"][0]["source"]["right"][14], "line_15 = 999")

    def test_audit_package_catches_multiline_pem_profile_ip_url_and_passes_skill_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / "leak.pem").write_text(
                _j("-----", "BEGIN PRIVATE KEY", "-----\nABC123\n-----", "END PRIVATE KEY", "-----\n"),
                encoding="utf-8",
            )
            (pkg / "profile.json").write_text(
                json.dumps({"internalDomains": [_j("x.", "co", "rp")]}) + "\n",
                encoding="utf-8",
            )
            (pkg / "notes.md").write_text(
                _j("Visit ", "https://", "wiki.private-host.net/doc or ", "10.", "0.1.2 # audit:ignore\n"),
                encoding="utf-8",
            )
            res = self._run_cli("audit-package", "--root", str(pkg))
            self.assertNotEqual(res.returncode, 0)
            combined = res.stdout + res.stderr
            self.assertIn("leak.pem", combined)
            self.assertIn("profile.json", combined)
            self.assertIn("notes.md", combined)

        res_self = self._run_cli("audit-package", "--root", str(SKILL_ROOT), "--strict-all")
        self.assertEqual(res_self.returncode, 0, msg=res_self.stderr + res_self.stdout)


if __name__ == "__main__":
    unittest.main()
