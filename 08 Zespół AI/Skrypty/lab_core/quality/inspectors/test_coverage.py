"""lab_core.quality.inspectors.test_coverage - Inspektor pokrycia testami unittest (AST)
Standard: 100% Python Standard Library. Zero-Pip.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import Optional

from lab_core.config import ConfigError
from lab_core.constants import (
    IGNORED_DIRS,
    IGNORED_FILES,
    LEGACY_SCRIPTS_WITHOUT_DIRECT_TEST,
)
from lab_core.markdown import normalize_nfc
from lab_core.quality.context import QualityContext, QualityInspector

_IGNORED_ENGINE_SUBDIRS = IGNORED_DIRS | {".venv", "venv", "env", "tests"}


def _is_unittest_testcase_base(base: ast.expr) -> bool:
    """Sprawdza, czy klasa bazowa wygląda na unittest.TestCase (lub TestCase)."""
    if isinstance(base, ast.Name):
        return base.id == "TestCase"
    if isinstance(base, ast.Attribute):
        return base.attr == "TestCase"
    return False


def _validate_unittest_ast(test_path: Path) -> Optional[str]:
    """Weryfikuje przez AST, czy plik testowy zawiera klasę TestCase z metodą test_*."""
    try:
        source = test_path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"Błąd odczytu pliku testowego: {exc}"

    try:
        tree = ast.parse(source, filename=str(test_path))
    except SyntaxError as exc:
        return f"Błąd składni w pliku testowym (linia {exc.lineno}): {exc.msg}"

    has_testcase_with_test = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(_is_unittest_testcase_base(b) for b in node.bases):
            has_test_method = any(
                isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_")
                for item in node.body
            )
            if has_test_method:
                has_testcase_with_test = True
                break

    if not has_testcase_with_test:
        return "Plik testowy nie zawiera klasy unittest.TestCase z metodą test_*."
    return None


class TestCoverageInspector(QualityInspector):
    """Weryfikuje obecność i strukturę AST testów unittest dla skryptów w jądrze silnika."""

    name: str = "test_coverage"

    def inspect(self, ctx: QualityContext) -> None:
        total_scripts = 0
        covered_scripts = 0
        legacy_missing = 0
        errors = 0

        aiteam_room_id: Optional[str] = None
        aiteam_room_path = "08 Zespół AI"
        try:
            aiteam_room = ctx.config.get_room_by_role("governance-and-engine")
            aiteam_room_id = aiteam_room.id
            aiteam_room_path = aiteam_room.path
        except ConfigError:
            if "08" in ctx.config.rooms:
                aiteam_room = ctx.config.get_room("08")
                aiteam_room_id = aiteam_room.id
                aiteam_room_path = aiteam_room.path

        code_layout = getattr(ctx.config, "code_layout", None)
        canonical_engine_rel = getattr(code_layout, "canonical_engine", f"{aiteam_room_path}/Skrypty")

        scripts_dir = ctx.vault_root / canonical_engine_rel
        if not scripts_dir.is_dir():
            fallback_dir = ctx.vault_root / aiteam_room_path / "Skrypty"
            scripts_dir = fallback_dir if fallback_dir.is_dir() else scripts_dir

        if not scripts_dir.is_dir():
            ctx.stats["test_coverage_total_scripts"] = 0
            ctx.stats["test_coverage_covered_scripts"] = 0
            ctx.stats["test_coverage_legacy_missing"] = 0
            ctx.stats["test_coverage_errors"] = 0
            return

        tests_dir = scripts_dir / "tests"

        for root, dirs, files in os.walk(scripts_dir):
            dirs[:] = sorted(
                d for d in dirs
                if d not in _IGNORED_ENGINE_SUBDIRS and not d.startswith(".tmp")
            )
            root_path = Path(root)
            for fname in sorted(files):
                if (
                    fname in IGNORED_FILES
                    or fname.startswith(".tmp")
                    or not fname.endswith(".py")
                    or fname == "__init__.py"
                ):
                    continue

                total_scripts += 1
                file_path = root_path / fname
                rel_engine = normalize_nfc((root_path.relative_to(scripts_dir) / fname).as_posix())
                rel_vault = (root_path.relative_to(ctx.vault_root) / fname).as_posix()
                expected_test_name = f"test_{file_path.stem}.py"
                expected_test_path = tests_dir / expected_test_name

                if expected_test_path.is_file():
                    ast_err = _validate_unittest_ast(expected_test_path)
                    if ast_err:
                        errors += 1
                        rel_test_vault = (expected_test_path.relative_to(ctx.vault_root)).as_posix()
                        ctx.add_finding(
                            level="error",
                            category="test_coverage",
                            room=aiteam_room_id,
                            path=rel_test_vault,
                            message=f"Nieprawidłowy test '{rel_test_vault}' dla '{rel_engine}': {ast_err}",
                        )
                    else:
                        covered_scripts += 1
                elif rel_engine in LEGACY_SCRIPTS_WITHOUT_DIRECT_TEST:
                    legacy_missing += 1
                    ctx.add_finding(
                        level="warning",
                        category="test_coverage",
                        room=aiteam_room_id,
                        path=rel_vault,
                        message=(
                            f"Starszy skrypt legacy '{rel_engine}' nie ma dedykowanego pliku "
                            f"'tests/{expected_test_name}'."
                        ),
                    )
                else:
                    errors += 1
                    ctx.add_finding(
                        level="error",
                        category="test_coverage",
                        room=aiteam_room_id,
                        path=rel_vault,
                        message=(
                            f"Nowy skrypt '{rel_engine}' nie ma wymaganego testu jednostkowego "
                            f"'tests/{expected_test_name}'."
                        ),
                    )

        ctx.stats["test_coverage_total_scripts"] = total_scripts
        ctx.stats["test_coverage_covered_scripts"] = covered_scripts
        ctx.stats["test_coverage_legacy_missing"] = legacy_missing
        ctx.stats["test_coverage_errors"] = errors
