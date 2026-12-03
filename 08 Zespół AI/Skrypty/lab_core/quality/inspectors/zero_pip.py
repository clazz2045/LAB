"""lab_core.quality.inspectors.zero_pip - Inspektor AST dla reguły Zero-Pip (100% stdlib)
Standard: 100% Python Standard Library. Zero-Pip.
"""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path
from typing import List, Optional, Set, Tuple

from lab_core.config import ConfigError
from lab_core.constants import IGNORED_DIRS, IGNORED_FILES
from lab_core.quality.context import QualityContext, QualityInspector

_IGNORED_ENGINE_SUBDIRS = IGNORED_DIRS | {".venv", "venv", "env"}
_OPTIONAL_IMPORT_EXCEPTIONS: Set[str] = {
    "ImportError",
    "ModuleNotFoundError",
}


def _discover_local_modules(directory: Path) -> Set[str]:
    """Zwraca nazwy lokalnych modułów (.py) i pakietów (__init__.py) w danym katalogu."""
    modules: Set[str] = set()
    if not directory.is_dir():
        return modules
    try:
        for entry in directory.iterdir():
            if entry.name.startswith(".") or entry.name in _IGNORED_ENGINE_SUBDIRS:
                continue
            if entry.is_file() and entry.suffix == ".py":
                modules.add(entry.stem)
            elif entry.is_dir() and (entry / "__init__.py").is_file():
                modules.add(entry.name)
    except OSError:
        pass
    return modules


def _handler_catches_import_error(handler: ast.ExceptHandler) -> bool:
    """Sprawdza czy klauzula except jawnie obsługuje ImportError lub ModuleNotFoundError."""
    if handler.type is None:
        return False
    if isinstance(handler.type, ast.Name):
        return handler.type.id in _OPTIONAL_IMPORT_EXCEPTIONS
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in _OPTIONAL_IMPORT_EXCEPTIONS
            for elt in handler.type.elts
        )
    return False


def _try_allows_optional_import(node: ast.Try) -> bool:
    return any(_handler_catches_import_error(h) for h in node.handlers)


class _ImportVisitor(ast.NodeVisitor):
    """Wizytator AST zbierający bezwarunkowe importy z pominięciem opcjonalnych bloków try/except."""

    def __init__(self) -> None:
        self.imports: List[Tuple[int, str]] = []
        self._optional_depth: int = 0

    def visit_Try(self, node: ast.Try) -> None:
        is_optional = _try_allows_optional_import(node)
        if is_optional:
            self._optional_depth += 1
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            if is_optional:
                self._optional_depth -= 1

        for handler in node.handlers:
            self.visit(handler)
        for stmt in node.orelse:
            self.visit(stmt)
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_Import(self, node: ast.Import) -> None:
        if self._optional_depth == 0:
            for alias in node.names:
                top_mod = alias.name.split(".")[0]
                if top_mod:
                    self.imports.append((node.lineno, top_mod))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if self._optional_depth == 0 and node.level == 0 and node.module:
            top_mod = node.module.split(".")[0]
            if top_mod:
                self.imports.append((node.lineno, top_mod))


class ZeroPipInspector(QualityInspector):
    """Weryfikuje przez AST, czy skrypty w jądrze silnika używają wyłącznie stdlib i modułów lokalnych."""

    name: str = "zero_pip"

    def inspect(self, ctx: QualityContext) -> None:
        violations = 0
        checked_files = 0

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
            ctx.stats["zero_pip_checked_files"] = 0
            ctx.stats["zero_pip_violations"] = 0
            return

        stdlib_modules: Set[str] = set(getattr(sys, "stdlib_module_names", frozenset())) | set(
            sys.builtin_module_names
        )
        base_allowed = (
            stdlib_modules
            | _discover_local_modules(scripts_dir)
            | _discover_local_modules(ctx.vault_root)
        )

        for root, dirs, files in os.walk(scripts_dir):
            dirs[:] = sorted(
                d for d in dirs
                if d not in _IGNORED_ENGINE_SUBDIRS and not d.startswith(".tmp")
            )
            root_path = Path(root)
            sibling_modules = _discover_local_modules(root_path)
            allowed_here = base_allowed | sibling_modules

            for fname in sorted(files):
                if not fname.endswith(".py") or fname in IGNORED_FILES or fname.startswith(".tmp"):
                    continue

                py_path = root_path / fname
                rel_vault = (root_path.relative_to(ctx.vault_root) / fname).as_posix()
                checked_files += 1

                try:
                    source = py_path.read_text(encoding="utf-8")
                    tree = ast.parse(source, filename=str(py_path))
                except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                    violations += 1
                    ctx.add_finding(
                        level="error",
                        category="zero_pip",
                        room=aiteam_room_id,
                        path=rel_vault,
                        message=f"Nie można przeanalizować AST pliku '{fname}': {exc}",
                    )
                    continue

                visitor = _ImportVisitor()
                visitor.visit(tree)

                reported_mods: Set[str] = set()
                for lineno, mod_name in visitor.imports:
                    if mod_name in allowed_here or mod_name in reported_mods:
                        continue
                    reported_mods.add(mod_name)
                    violations += 1
                    ctx.add_finding(
                        level="error",
                        category="zero_pip",
                        room=aiteam_room_id,
                        path=rel_vault,
                        message=(
                            f"Naruszenie Zero-Pip w {rel_vault}:{lineno}: "
                            f"import '{mod_name}' nie należy do stdlib ani modułów lokalnych silnika."
                        ),
                    )

        ctx.stats["zero_pip_checked_files"] = checked_files
        ctx.stats["zero_pip_violations"] = violations
