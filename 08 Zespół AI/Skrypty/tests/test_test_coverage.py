#!/usr/bin/env python3
"""test_test_coverage.py - Testy bramki pokrycia testami unittest (TestCoverageInspector)
Standard: 100% Python Standard Library (unittest, tempfile). Zero-Pip.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

_script_dir = Path(__file__).resolve().parent.parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from lab_core.config import ConfigManager, find_vault_root
from lab_core.quality.context import QualityContext
from lab_core.quality.inspectors.test_coverage import TestCoverageInspector


class TestTestCoverageInspector(unittest.TestCase):
    """Weryfikuje deterministyczną bramkę pokrycia testami unittest."""

    def _make_vault(self, tmp_str: str) -> tuple[Path, Path]:
        real_vault = find_vault_root(_script_dir)
        cfg_text = (real_vault / "lab.config.toml").read_text(encoding="utf-8")
        tmp_vault = Path(tmp_str) / "Vault"
        tmp_vault.mkdir(parents=True, exist_ok=True)
        (tmp_vault / "lab.config.toml").write_text(cfg_text, encoding="utf-8")
        scripts_dir = tmp_vault / "08 Zespół AI" / "Skrypty"
        (scripts_dir / "tests").mkdir(parents=True, exist_ok=True)
        return tmp_vault, scripts_dir

    def test_valid_script_with_unittest_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_vault, scripts_dir = self._make_vault(tmp_str)
            (scripts_dir / "new_tool.py").write_text("def run(): return 1\n", encoding="utf-8")
            (scripts_dir / "tests" / "test_new_tool.py").write_text(
                "import unittest\n"
                "class TestNewTool(unittest.TestCase):\n"
                "    def test_run(self):\n"
                "        self.assertEqual(1, 1)\n",
                encoding="utf-8",
            )

            ctx = QualityContext(vault_root=tmp_vault, config=ConfigManager(vault_root=tmp_vault))
            TestCoverageInspector().inspect(ctx)

            self.assertEqual(ctx.stats.get("test_coverage_total_scripts"), 1)
            self.assertEqual(ctx.stats.get("test_coverage_covered_scripts"), 1)
            self.assertEqual(ctx.stats.get("test_coverage_errors"), 0)
            self.assertEqual(ctx.findings, [])

    def test_new_script_without_test_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_vault, scripts_dir = self._make_vault(tmp_str)
            (scripts_dir / "brand_new_script.py").write_text("x = 1\n", encoding="utf-8")

            ctx = QualityContext(vault_root=tmp_vault, config=ConfigManager(vault_root=tmp_vault))
            TestCoverageInspector().inspect(ctx)

            errors = [f for f in ctx.findings if f.level == "error" and f.category == "test_coverage"]
            self.assertEqual(len(errors), 1)
            self.assertEqual(ctx.stats.get("test_coverage_errors"), 1)
            self.assertIn("brand_new_script.py", errors[0].message)
            self.assertIn("test_brand_new_script.py", errors[0].message)

    def test_empty_or_non_unittest_test_file_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_vault, scripts_dir = self._make_vault(tmp_str)
            (scripts_dir / "dummy_a.py").write_text("x = 1\n", encoding="utf-8")
            (scripts_dir / "tests" / "test_dummy_a.py").write_text("# pusta wydmuszka\n", encoding="utf-8")

            (scripts_dir / "dummy_b.py").write_text("x = 2\n", encoding="utf-8")
            (scripts_dir / "tests" / "test_dummy_b.py").write_text(
                "import unittest\n"
                "class NotATest(unittest.TestCase):\n"
                "    def helper(self):\n"
                "        pass\n",
                encoding="utf-8",
            )

            (scripts_dir / "dummy_c.py").write_text("x = 3\n", encoding="utf-8")
            (scripts_dir / "tests" / "test_dummy_c.py").write_text("def broken(:\n", encoding="utf-8")

            ctx = QualityContext(vault_root=tmp_vault, config=ConfigManager(vault_root=tmp_vault))
            TestCoverageInspector().inspect(ctx)

            errors = [f for f in ctx.findings if f.level == "error" and f.category == "test_coverage"]
            self.assertEqual(len(errors), 3)
            self.assertEqual(ctx.stats.get("test_coverage_errors"), 3)

    def test_legacy_script_without_direct_test_warns_instead_of_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_vault, scripts_dir = self._make_vault(tmp_str)
            (scripts_dir / "check_quality.py").write_text("def main(): return 0\n", encoding="utf-8")

            ctx = QualityContext(vault_root=tmp_vault, config=ConfigManager(vault_root=tmp_vault))
            TestCoverageInspector().inspect(ctx)

            errors = [f for f in ctx.findings if f.level == "error" and f.category == "test_coverage"]
            warnings = [f for f in ctx.findings if f.level == "warning" and f.category == "test_coverage"]
            self.assertEqual(errors, [])
            self.assertEqual(len(warnings), 1)
            self.assertEqual(ctx.stats.get("test_coverage_legacy_missing"), 1)
            self.assertIn("check_quality.py", warnings[0].message)

    def test_real_engine_has_zero_test_coverage_errors(self) -> None:
        vault_root = find_vault_root(_script_dir)
        cfg = ConfigManager(vault_root=vault_root)
        ctx = QualityContext(vault_root=vault_root, config=cfg)
        TestCoverageInspector().inspect(ctx)

        errors = [f for f in ctx.findings if f.level == "error" and f.category == "test_coverage"]
        self.assertEqual(errors, [], errors)
        self.assertEqual(ctx.stats.get("test_coverage_errors"), 0)
        self.assertGreater(ctx.stats.get("test_coverage_covered_scripts", 0), 0)


if __name__ == "__main__":
    unittest.main()
