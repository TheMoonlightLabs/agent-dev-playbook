#!/usr/bin/env python3
"""Unit tests for the zero-dep agentic coding harness tools."""

import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import agents_md_lint
import critic_loop
import repo_map
import surgical_patch


class TestSurgicalPatch(unittest.TestCase):
    def test_exact_and_syntax_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "sample.py"
            f.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

            # Valid exact edit
            res = surgical_patch.patch_file(str(f), [("return a + b", "return a + b + 1")])
            self.assertIsNone(res.error)
            self.assertEqual(res.match_modes, ["exact"])
            self.assertIn("return a + b + 1", f.read_text(encoding="utf-8"))

            # Broken syntax should roll back without modifying disk
            bad = surgical_patch.patch_file(str(f), [("return a + b + 1", "return (a +")])
            self.assertFalse(bad.syntax_ok)
            self.assertIn("Syntax check failed", bad.error or "")
            self.assertIn("return a + b + 1", f.read_text(encoding="utf-8"))

    def test_fuzzy_and_blocks_parser(self) -> None:
        raw = (
            "app.py\n"
            "<<<<<<< SEARCH\n"
            "x = 1\n"
            "=======\n"
            "x = 2\n"
            ">>>>>>> REPLACE\n"
        )
        blocks = surgical_patch.parse_blocks(raw)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].file_path, "app.py")
        self.assertEqual(blocks[0].replace, "x = 2")


class TestRepoMap(unittest.TestCase):
    def test_reference_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "core.py").write_text("def compute_hash(data):\n    return hash(data)\n", encoding="utf-8")
            (root / "a.py").write_text("from core import compute_hash\ncompute_hash('x')\n", encoding="utf-8")
            (root / "b.py").write_text("from core import compute_hash\ncompute_hash('y')\n", encoding="utf-8")

            res = repo_map.build_repo_map(root=td, max_chars=4000)
            self.assertTrue(res["ok"])
            self.assertEqual(res["total_indexed_files"], 1)
            self.assertIn("core.py", res["repo_map"])
            self.assertIn("def compute_hash(data)", res["repo_map"])


class TestCriticLoop(unittest.TestCase):
    def test_detects_secret_and_debug(self) -> None:
        fake_diff = (
            "+++ b/app.py\n"
            "+api_key = '" + "sk_" + "live_1234567890abcdef" + "'\n"
            "+breakpoint()\n"
        )
        findings = critic_loop.inspect_diff(fake_diff, max_diff_lines=100)
        codes = {f["code"] for f in findings}
        self.assertIn("secret_generic_secret", codes)
        self.assertIn("debug_breakpoint", codes)


class TestAgentsMdLint(unittest.TestCase):
    def test_init_and_lint_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = agents_md_lint.lint_agents_md(root=td, init=True)
            self.assertTrue(res["ok"], res.get("issues"))
            self.assertTrue((Path(td) / "AGENTS.md").exists())


    def test_surgical_patch_rejects_root_escape(self):
        with tempfile.TemporaryDirectory() as outer:
            inner = Path(outer) / "workspace"
            inner.mkdir()
            secret = Path(outer) / "outside.txt"
            secret.write_text("do not touch\n", encoding="utf-8")
            res = surgical_patch.patch_file(
                str(secret),
                [("do not touch", "pwned")],
                root=str(inner),
            )
            self.assertEqual(res.applied, 0)
            self.assertIn("escapes workspace root", res.error or "")
            self.assertEqual(secret.read_text(encoding="utf-8"), "do not touch\n")

    def test_critic_loop_no_shell_injection(self):
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "pwned"
            res = critic_loop._run(f"python3 -c 'print(1)' ; touch {marker}", cwd=td)
            self.assertFalse(marker.exists())

if __name__ == "__main__":
    unittest.main()
