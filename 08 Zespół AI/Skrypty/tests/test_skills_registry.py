#!/usr/bin/env python3
"""test_skills_registry.py - Testy jednostkowe 3-poziomowego systemu skilli LAB 3.0
Standard: 100% Python Standard Library (unittest, tempfile, subprocess, json). Zero-Pip.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

_script_dir = Path(__file__).resolve().parent.parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from core_config import ConfigManager, find_vault_root
from lab_core.quality.context import QualityContext
from lab_core.quality.inspectors.skills import SkillsInspector
from lab_core.skills import (
    discover_environment_skills,
    discover_skills,
    get_skills_dir,
    parse_skill_file,
    parse_skills_map_from_frontmatter_lines,
    read_project_skill_config,
)
from projects import ProjectManager
from session_bootstrap import SessionBootstrap


def _build_minimal_vault(vault_root: Path) -> ConfigManager:
    for room in (
        "01 Skrzynka",
        "02 Warsztat",
        "03 Projekty/_archiwum",
        "04 Operacje",
        "05 Baza Wiedzy",
        "06 Zasoby",
        "07 Bazy Danych",
        "08 Zespół AI/Skille",
    ):
        (vault_root / room).mkdir(parents=True, exist_ok=True)

    real_root = find_vault_root(_script_dir)
    shutil.copy(real_root / "lab.config.toml", vault_root / "lab.config.toml")
    shutil.copy(real_root / "AGENTS.md", vault_root / "AGENTS.md")

    real_hooks = real_root / ".agents" / "hooks.json"
    if real_hooks.is_file():
        (vault_root / ".agents").mkdir(parents=True, exist_ok=True)
        shutil.copy(real_hooks, vault_root / ".agents" / "hooks.json")

    real_roles = real_root / "08 Zespół AI" / "Role"
    if real_roles.is_dir():
        shutil.copytree(real_roles, vault_root / "08 Zespół AI" / "Role")

    (vault_root / "02 Warsztat" / "Dashboard LAB.md").write_text("---\ntype: cockpit-dashboard\n---\n# Dashboard\n", encoding="utf-8")
    (vault_root / "03 Projekty" / "_Spis Projektów.md").write_text("# Spis Projektów\n", encoding="utf-8")
    (vault_root / "04 Operacje" / "_Spis Operacji.md").write_text("# Spis Operacji\n", encoding="utf-8")
    return ConfigManager(vault_root=vault_root)


class TestSkillsParserAndRegistry(unittest.TestCase):
    """Testy parsera SKILL.md, półki 08 Zespół AI/Skille/ oraz mapy skills_map."""

    def test_discover_skills_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)
            skills_dir = get_skills_dir(root, cfg)
            self.assertEqual(skills_dir, root.resolve() / "08 Zespół AI" / "Skille")

            (skills_dir / ".gitkeep").write_text("", encoding="utf-8")

            # 1. Poprawny skill
            ok_dir = skills_dir / "ui-ux-pro-max"
            ok_dir.mkdir()
            (ok_dir / "SKILL.md").write_text(
                "---\n"
                "name: ui-ux-pro-max\n"
                'description: "System projektowy i palety UI"\n'
                "role: designer\n"
                "source: community/awesome-skills\n"
                "---\n# UI/UX Pro Max\n",
                encoding="utf-8",
            )

            # 2. Skill bez wymaganych pól (error) i bez role/source (warning)
            bad_dir = skills_dir / "broken-skill"
            bad_dir.mkdir()
            (bad_dir / "SKILL.md").write_text(
                "---\nname: broken-skill\n---\n# Brak opisu\n",
                encoding="utf-8",
            )

            # 3. Katalog bez SKILL.md
            empty_dir = skills_dir / "missing-entry"
            empty_dir.mkdir()

            discovered = discover_skills(root, cfg)
            by_slug = {s.slug: s for s in discovered}
            self.assertEqual(set(by_slug.keys()), {"ui-ux-pro-max", "broken-skill", "missing-entry"})

            self.assertTrue(by_slug["ui-ux-pro-max"].valid)
            self.assertEqual(by_slug["ui-ux-pro-max"].role, "designer")
            self.assertEqual(by_slug["ui-ux-pro-max"].source, "community/awesome-skills")
            self.assertEqual(by_slug["ui-ux-pro-max"].errors, [])

            self.assertFalse(by_slug["broken-skill"].valid)
            self.assertTrue(any("description" in e for e in by_slug["broken-skill"].errors))
            self.assertTrue(any("role" in w for w in by_slug["broken-skill"].warnings))

            self.assertFalse(by_slug["missing-entry"].has_skill_file)
            self.assertFalse(by_slug["missing-entry"].valid)

    def test_parse_skill_file_unclosed_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "unclosed" / "SKILL.md"
            p.parent.mkdir()
            p.write_text("---\nname: test\n", encoding="utf-8")
            meta = parse_skill_file(p)
            self.assertFalse(meta.valid)
            self.assertTrue(any("frontmatter" in e.lower() for e in meta.errors))

    def test_parse_skills_map_variants(self) -> None:
        self.assertEqual(parse_skills_map_from_frontmatter_lines(["skills_map: {}"]), {})
        self.assertEqual(
            parse_skills_map_from_frontmatter_lines(["skills_map: {designer: [ui-ux, color-lab], engineer: []}"]),
            {"designer": ["ui-ux", "color-lab"], "engineer": []},
        )
        multiline = [
            "project_type: commercial",
            "skills_map:",
            "  designer:",
            "    - ui-ux-pro-max",
            '    - "typography-craft"',
            "  engineer: []",
            "  researcher: deep-source",
            "updated: 2026-11-27",
        ]
        self.assertEqual(
            parse_skills_map_from_frontmatter_lines(multiline),
            {
                "designer": ["ui-ux-pro-max", "typography-craft"],
                "engineer": [],
                "researcher": ["deep-source"],
            },
        )

    def test_read_project_skill_config_ignores_plan_and_reads_canonical_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "03 Projekty" / "PR-099 Test"
            proj.mkdir(parents=True)
            card = proj / "PR-099 Test.md"
            card.write_text("---\nproject_type: internal\nskill_mode: standard\n---\n", encoding="utf-8")

            # Gdy istnieje zarówno PR-*.md jak i PLAN.md, PLAN.md jest całkowicie ignorowany
            (proj / "PLAN.md").write_text(
                "---\nproject_type: commercial\nskill_mode: custom\nskills_map:\n  designer: [ui-ux]\n---\n",
                encoding="utf-8",
            )
            cfg_with_plan = read_project_skill_config(proj, vault_root=root)
            self.assertEqual(cfg_with_plan.project_type, "internal")
            self.assertEqual(cfg_with_plan.skill_mode, "standard")
            self.assertEqual(cfg_with_plan.skills_map, {})
            self.assertEqual(cfg_with_plan.source_file, "03 Projekty/PR-099 Test/PR-099 Test.md")

            # Sam PLAN.md bez PR-*.md/OP-*.md nie jest rozpoznawany jako karta projektu
            only_plan_dir = root / "03 Projekty" / "PR-098 Tylko Plan"
            only_plan_dir.mkdir(parents=True)
            (only_plan_dir / "PLAN.md").write_text(
                "---\nproject_type: commercial\nskill_mode: custom\nskills_map:\n  designer: [ui-ux]\n---\n",
                encoding="utf-8",
            )
            cfg_only_plan = read_project_skill_config(only_plan_dir, vault_root=root)
            self.assertEqual(cfg_only_plan.project_type, "internal")
            self.assertEqual(cfg_only_plan.skill_mode, "standard")
            self.assertEqual(cfg_only_plan.skills_map, {})
            self.assertIsNone(cfg_only_plan.source_file)

            # Kanoniczna karta operacji OP-*.md jest rozpoznawana
            op_dir = root / "04 Operacje" / "OP-012 Rutyna"
            op_dir.mkdir(parents=True)
            (op_dir / "OP-012 Rutyna.md").write_text(
                "---\nproject_type: commercial\nskill_mode: custom\nskills_map:\n  engineer: [lab-python-architecture]\n---\n",
                encoding="utf-8",
            )
            cfg_op = read_project_skill_config(op_dir, vault_root=root)
            self.assertEqual(cfg_op.project_type, "commercial")
            self.assertEqual(cfg_op.skill_mode, "custom")
            self.assertEqual(cfg_op.skills_map, {"engineer": ["lab-python-architecture"]})
            self.assertEqual(cfg_op.source_file, "04 Operacje/OP-012 Rutyna/OP-012 Rutyna.md")


class TestProjectsAndBootstrapSkills(unittest.TestCase):
    """Testy integracji skilli w projects.py i session_bootstrap.py."""

    def test_create_project_defaults_and_commercial_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_minimal_vault(root)
            mgr = ProjectManager(root)

            # Domyślnie: internal + standard (w karcie PR-*.md, bez PLAN.md)
            p1 = mgr.create_project("Projekt Wewnętrzny")
            plan1 = p1.folder_path / "PLAN.md"
            self.assertFalse(plan1.exists())
            self.assertTrue(p1.card_path.is_file())
            card1_text = p1.card_path.read_text(encoding="utf-8")
            self.assertNotIn("[[PLAN.md]]", card1_text)
            self.assertIn("project_type: internal", card1_text)
            self.assertIn("skill_mode: standard", card1_text)
            self.assertIn("skills_map: {}", card1_text)
            cfg1 = read_project_skill_config(p1.folder_path, vault_root=root)
            self.assertEqual(cfg1.project_type, "internal")
            self.assertEqual(cfg1.skill_mode, "standard")
            self.assertEqual(cfg1.skills_map, {})

            # Commercial + standard -> ostrzeżenie
            with self.assertWarns(UserWarning):
                p2 = mgr.create_project("Projekt Komercyjny Std", project_type="commercial", skill_mode="standard")
            cfg2 = read_project_skill_config(p2.folder_path, vault_root=root)
            self.assertEqual(cfg2.project_type, "commercial")
            self.assertEqual(cfg2.skill_mode, "standard")

            # CLI --project-type commercial --skill-mode custom
            proc = subprocess.run(
                [
                    sys.executable,
                    str(_script_dir / "projects.py"),
                    "--vault-root",
                    str(root),
                    "--create",
                    "Projekt Custom CLI",
                    "--project-type",
                    "commercial",
                    "--skill-mode",
                    "custom",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            cfg3 = read_project_skill_config(root / "03 Projekty" / "PR-003 Projekt Custom CLI", vault_root=root)
            self.assertEqual(cfg3.project_type, "commercial")
            self.assertEqual(cfg3.skill_mode, "custom")

            # CLI ostrzeżenie dla commercial + standard
            proc_warn = subprocess.run(
                [
                    sys.executable,
                    str(_script_dir / "projects.py"),
                    "--vault-root",
                    str(root),
                    "--create",
                    "Projekt Commercial Warn",
                    "--project-type",
                    "commercial",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_warn.returncode, 0)
            self.assertIn("OSTRZEŻENIE", proc_warn.stdout)

    def test_session_bootstrap_exposes_available_skills_and_project_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_minimal_vault(root)

            skill_dir = root / "08 Zespół AI" / "Skille" / "palette-pro"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: palette-pro\ndescription: Palety kolorów\nrole: designer\nsource: local\n---\n",
                encoding="utf-8",
            )

            mgr = ProjectManager(root)
            p = mgr.create_project("Aplikacja Testowa", project_type="commercial", skill_mode="custom")
            card_file = p.card_path
            card_file.write_text(
                card_file.read_text(encoding="utf-8").replace(
                    "skills_map: {}",
                    "skills_map:\n  designer:\n    - palette-pro",
                ),
                encoding="utf-8",
            )

            res = SessionBootstrap(vault_root=root).run()
            self.assertIn("available_skills", res)
            self.assertEqual(len(res["available_skills"]), 1)
            self.assertEqual(res["available_skills"][0]["slug"], "palette-pro")

            details = res["projects_summary"]["active_details"]
            self.assertEqual(len(details), 1)
            self.assertEqual(details[0]["project_type"], "commercial")
            self.assertEqual(details[0]["skill_mode"], "custom")
            self.assertEqual(details[0]["skills_map"], {"designer": ["palette-pro"]})


class TestSkillsInspector(unittest.TestCase):
    """Testy inspektora spójności skilli (SkillsInspector)."""

    def test_custom_empty_skills_map_and_archived_projects_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)

            # Aktywny projekt z pustym skills_map: {} (stan przejściowy) -> 0 błędów/ostrzeżeń
            p_act = root / "03 Projekty" / "PR-001 Przejściowy"
            p_act.mkdir(parents=True)
            (p_act / "PR-001 Przejściowy.md").write_text(
                "---\nid: PR-001\nstatus: active\nproject_type: commercial\nskill_mode: custom\nskills_map: {}\n---\n",
                encoding="utf-8",
            )

            # Archiwalny projekt z nieistniejącym skillem -> ignorowany
            p_arch = root / "03 Projekty" / "_archiwum" / "PR-002 Stary"
            p_arch.mkdir(parents=True)
            (p_arch / "PR-002 Stary.md").write_text(
                "---\nid: PR-002\nstatus: completed\nskill_mode: custom\nskills_map:\n  designer: [ghost-skill]\n---\n",
                encoding="utf-8",
            )

            # Wstrzymany projekt z nieistniejącym skillem -> ignorowany
            p_paused = root / "03 Projekty" / "PR-003 Wstrzymany"
            p_paused.mkdir(parents=True)
            (p_paused / "PR-003 Wstrzymany.md").write_text(
                "---\nid: PR-003\nstatus: paused\nskill_mode: custom\nskills_map:\n  designer: [ghost-skill]\n---\n",
                encoding="utf-8",
            )

            ctx = QualityContext(vault_root=root, config=cfg)
            SkillsInspector(env_search_dirs=[]).inspect(ctx)
            self.assertEqual(ctx.findings, [])
            self.assertEqual(ctx.stats["custom_skill_projects"], 1)

    def test_shelf_env_and_missing_skill_levels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)

            # Skill na półce LAB
            shelf_skill = root / "08 Zespół AI" / "Skille" / "shelf-skill"
            shelf_skill.mkdir(parents=True)
            (shelf_skill / "SKILL.md").write_text(
                "---\nname: shelf-skill\ndescription: Lokalny skill\nrole: designer\nsource: lab\n---\n",
                encoding="utf-8",
            )

            # Skill wyłącznie w środowisku testowym
            env_root = root / ".fake_env_skills"
            env_skill = env_root / "env-only-skill"
            env_skill.mkdir(parents=True)
            (env_skill / "SKILL.md").write_text(
                "---\nname: env-only-skill\ndescription: Skill środowiskowy\n---\n",
                encoding="utf-8",
            )

            # Aktywny projekt odwołujący się do: shelf-skill (OK), env-only-skill (warn), missing-skill (error), engineer: [] (skip)
            p_act = root / "03 Projekty" / "PR-010 Test Custom"
            p_act.mkdir(parents=True)
            (p_act / "PR-010 Test Custom.md").write_text(
                "---\n"
                "type: project\n"
                "id: PR-010\n"
                "status: active\n"
                "project_type: commercial\n"
                "skill_mode: custom\n"
                "skills_map:\n"
                "  designer:\n"
                "    - shelf-skill\n"
                "    - env-only-skill\n"
                "    - missing-skill\n"
                "  engineer: []\n"
                "---\n",
                encoding="utf-8",
            )

            ctx = QualityContext(vault_root=root, config=cfg)
            SkillsInspector(env_search_dirs=[env_root]).inspect(ctx)

            warnings = [f for f in ctx.findings if f.level == "warning"]
            errors = [f for f in ctx.findings if f.level == "error"]
            self.assertEqual(len(warnings), 1)
            self.assertIn("env-only-skill", warnings[0].message)
            self.assertEqual(len(errors), 1)
            self.assertIn("missing-skill", errors[0].message)

            # Konfiguracja [skills].missing_shelf_level = "error" podnosi brak na półce do error
            toml_path = root / "lab.config.toml"
            toml_path.write_text(
                toml_path.read_text(encoding="utf-8") + '\n[skills]\nmissing_shelf_level = "error"\n',
                encoding="utf-8",
            )
            cfg_strict = ConfigManager(vault_root=root)
            ctx_strict = QualityContext(vault_root=root, config=cfg_strict)
            SkillsInspector(env_search_dirs=[env_root]).inspect(ctx_strict)
            errors_strict = [f for f in ctx_strict.findings if f.level == "error"]
            self.assertEqual(len(errors_strict), 2)

            # Weryfikacja discover_environment_skills
            env_map = discover_environment_skills(root, search_dirs=[env_root])
            self.assertIn("env-only-skill", env_map)

    def test_skills_inspector_rejects_noncanonical_role_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)
            proj = root / "03 Projekty" / "PR-022 Test Role"
            proj.mkdir(parents=True)
            (proj / "PR-022 Test Role.md").write_text(
                "---\n"
                "id: PR-022\n"
                "status: active\n"
                "project_type: internal\n"
                "skill_mode: custom\n"
                "skills_map:\n"
                "  maks: []\n"
                "  designer: []\n"
                "---\n",
                encoding="utf-8",
            )
            ctx = QualityContext(vault_root=root, config=cfg)
            SkillsInspector(env_search_dirs=[]).inspect(ctx)

            errors = [f for f in ctx.findings if f.level == "error" and f.category == "skills"]
            self.assertEqual(len(errors), 1)
            self.assertIn("maks", errors[0].message)
            self.assertIn("engineer", errors[0].message)
            self.assertEqual(ctx.stats.get("skill_consistency_errors"), 1)

    def test_plan_md_without_canonical_card_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)

            # Sam PLAN.md (lub inny niekanoniczny plik .md) bez PR-*.md / OP-*.md nie jest kartą projektu
            p_only_plan = root / "03 Projekty" / "PR-098 Tylko Plan"
            p_only_plan.mkdir(parents=True)
            (p_only_plan / "PLAN.md").write_text(
                "---\nid: PR-098\nstatus: active\nskill_mode: custom\nskills_map:\n  designer: [ghost-skill]\n---\n",
                encoding="utf-8",
            )
            (p_only_plan / "notatka.md").write_text(
                "---\nstatus: active\nskill_mode: custom\nskills_map:\n  designer: [ghost-skill]\n---\n",
                encoding="utf-8",
            )

            self.assertIsNone(SkillsInspector._find_project_card(p_only_plan))
            self.assertFalse(SkillsInspector._is_project_active(p_only_plan, None))

            ctx = QualityContext(vault_root=root, config=cfg)
            SkillsInspector(env_search_dirs=[]).inspect(ctx)
            self.assertEqual(ctx.findings, [])
            self.assertEqual(ctx.stats["custom_skill_projects"], 0)

            # Kanoniczna karta OP-*.md jest poprawnie rozpoznawana przez _find_project_card
            op_dir = root / "04 Operacje" / "OP-005 Rutyna"
            op_dir.mkdir(parents=True)
            op_card = op_dir / "OP-005 Rutyna.md"
            op_card.write_text("---\nid: OP-005\nstatus: active\n---\n", encoding="utf-8")
            self.assertEqual(SkillsInspector._find_project_card(op_dir), op_card)
            self.assertTrue(SkillsInspector._is_project_active(op_dir, op_card))

    def test_skills_inspector_detects_missing_subdirs_and_skips_standalone_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)
            skills_dir = root / "08 Zespół AI" / "Skille"

            # 1. Martwe odwołanie do scripts/search.py bez katalogu scripts/ -> warning
            dead_dir = skills_dir / "dead-ref-skill"
            dead_dir.mkdir(parents=True)
            (dead_dir / "SKILL.md").write_text(
                "---\nname: dead-ref-skill\ndescription: Test\nrole: designer\nsource: test\n---\n"
                "Uruchom `python scripts/search.py query`.\n",
                encoding="utf-8",
            )

            # 2. Świadoma adnotacja standalone (jak impeccable) -> brak ostrzeżenia
            standalone_dir = skills_dir / "standalone-skill"
            standalone_dir.mkdir(parents=True)
            (standalone_dir / "SKILL.md").write_text(
                "---\nname: standalone-skill\ndescription: Test\nrole: designer\nsource: test\n---\n"
                "> **Lokalna instancja LAB (standalone `SKILL.md`):** katalogi `reference/` oraz `scripts/` "
                "ze źródła upstream nie występują lokalnie. Nie uruchamiaj `scripts/cli`.\n",
                encoding="utf-8",
            )

            # 3. Istniejący katalog scripts/ -> brak ostrzeżenia
            ok_dir = skills_dir / "with-scripts"
            (ok_dir / "scripts").mkdir(parents=True)
            (ok_dir / "SKILL.md").write_text(
                "---\nname: with-scripts\ndescription: Test\nrole: engineer\nsource: test\n---\n"
                "Uruchom `python scripts/run.py`.\n",
                encoding="utf-8",
            )

            ctx = QualityContext(vault_root=root, config=cfg)
            SkillsInspector(env_search_dirs=[]).inspect(ctx)
            warnings = [f for f in ctx.findings if f.category == "skills" and f.level == "warning"]
            self.assertEqual(len(warnings), 1)
            self.assertIn("dead-ref-skill", warnings[0].message)
            self.assertIn("scripts/search.py", warnings[0].message)

    def test_subagents_list_skills_cli_and_cross_role_warning(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from lab_core.subagents import list_skills_index, main as subagents_main, validate_skill_argument

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _build_minimal_vault(root)
            skills_dir = root / "08 Zespół AI" / "Skille"

            for slug, role, desc in (
                ("eng-skill", "engineer", "Architektura Pythona"),
                ("des-skill", "designer", "System UI"),
            ):
                d = skills_dir / slug
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: {slug}\ndescription: {desc}\nrole: {role}\nsource: lab\n---\n",
                    encoding="utf-8",
                )

            all_items = list_skills_index(vault_root=root)
            self.assertEqual([i["slug"] for i in all_items], ["des-skill", "eng-skill"])

            eng_items = list_skills_index(vault_root=root, role="Maks")
            self.assertEqual([i["slug"] for i in eng_items], ["eng-skill"])

            out_buf = io.StringIO()
            with patch("lab_core.subagents.find_vault_root", return_value=root), redirect_stdout(out_buf):
                rc = subagents_main(["--list-skills", "--role", "designer"])
            self.assertEqual(rc, 0)
            self.assertIn("des-skill | System UI | 08 Zespół AI/Skille/des-skill/SKILL.md", out_buf.getvalue())
            self.assertNotIn("eng-skill", out_buf.getvalue())

            # Cross-role: Maks używa skilla designer -> ostrzeżenie na stderr, ale nadal dozwolone
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                ok, clean, err = validate_skill_argument(root, cfg, "engineer", "Maks", "des-skill")
            self.assertTrue(ok)
            self.assertEqual(clean, "des-skill")
            self.assertIsNone(err)
            self.assertIn("cross-role", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
