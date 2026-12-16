"""test_installer.py - Zestaw testów jednostkowych dla silnika instalatora LAB 2.0 (lab_core.installer)
Standard inżynieryjny: 100% Python Standard Library (unittest, tempfile, pathlib, subprocess, sys).
Weryfikuje deterministyczne powołanie czystej instancji, brak danych prywatnych i fail-safe.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.dont_write_bytecode = True

# Bootstrap sys.path
_scripts_dir = Path(__file__).resolve().parent.parent
_root_dir = _scripts_dir.parent.parent.resolve()
for _p in (_scripts_dir, _root_dir):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from lab_core.config import ConfigManager
from lab_core.diagnostics import DiagnosticItem, PreflightReport
from lab_core.installer import (
    InstallOptions,
    InstallResult,
    LabEngineInstaller,
    generate_initial_config_toml,
    install_lab_vault,
    install_project_capsule,
)
from lab_core.schema import verify_master_db


class TestLabInstaller(unittest.TestCase):
    """Testy powoływania nowej instancji LAB 2.0 przez LabEngineInstaller."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.target = Path(self.tmp_dir.name) / "NewLabVault"

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_clean_installation_structure_and_files(self):
        result = install_lab_vault(
            target_dir=self.target,
            instance_name="NEW_INSTANCE",
            user_name="Aleksander",
            call_sign="Olek",
            theme_preset="nord",
            coordinator_name="Adam",
            governance_name="Ada",
            skip_preflight=True,
            copy_engine=False,  # Izolowany test struktury bez kopiowania gigabajtów
        )
        self.assertTrue(result.success)
        self.assertIsNone(result.error_message)

        # 1. Sprawdzenie 8 pokoi rdzenia
        rooms = [
            "01 Skrzynka",
            "02 Warsztat",
            "03 Projekty",
            "04 Operacje",
            "05 Baza Wiedzy",
            "06 Zasoby",
            "07 Bazy Danych",
            "08 Zespół AI",
        ]
        for r in rooms:
            room_p = self.target / r
            self.assertTrue(room_p.is_dir(), f"Brak katalogu pokoju: {r}")

        # 2. Podfoldery specjalne
        self.assertTrue((self.target / "02 Warsztat" / "_archiwum").is_dir())
        self.assertTrue((self.target / "03 Projekty" / "_archiwum").is_dir())
        self.assertTrue((self.target / "04 Operacje" / "_archiwum").is_dir())
        self.assertTrue((self.target / "06 Zasoby" / "Notatki").is_dir())
        self.assertTrue((self.target / "06 Zasoby" / "Dokumenty").is_dir())

        # 3. Kanoniczne pliki zarządcze
        projects_md = self.target / "03 Projekty" / "_Spis Projektów.md"
        operations_md = self.target / "04 Operacje" / "_Spis Operacji.md"
        agents_md = self.target / "AGENTS.md"

        self.assertFalse((self.target / "02 Warsztat" / "Dashboard LAB.md").exists())
        self.assertTrue(projects_md.is_file())
        self.assertTrue(operations_md.is_file())
        self.assertTrue(agents_md.is_file())

        # 4. Weryfikacja czystości od danych prywatnych
        agents_content = agents_md.read_text(encoding="utf-8")
        self.assertIn("NEW_INSTANCE", agents_content)
        self.assertNotIn("Zbigniew", agents_content)
        self.assertNotIn("PR-002 Moja Muzyka", agents_content)

        projects_content = projects_md.read_text(encoding="utf-8")
        self.assertIn("NEW_INSTANCE", projects_content)
        self.assertNotIn("Zbigniew", projects_content)

        # 5. Konfiguracja .obsidian/
        obs_dir = self.target / ".obsidian"
        self.assertTrue((obs_dir / "appearance.json").is_file())
        self.assertTrue((obs_dir / "app.json").is_file())
        self.assertTrue((obs_dir / "bookmarks.json").is_file())
        self.assertTrue((obs_dir / "snippets" / "lab-design-tokens.css").is_file())

        # Weryfikacja app.json (attachmentFolderPath -> pokój ingestion, userIgnoreFilters -> biała lista root)
        app_cfg = json.loads((obs_dir / "app.json").read_text(encoding="utf-8"))
        self.assertEqual(app_cfg.get("attachmentFolderPath"), "01 Skrzynka")
        ignore_filters = app_cfg.get("userIgnoreFilters", [])
        self.assertTrue(ignore_filters)
        import re
        whitelist_filter = ignore_filters[0]
        self.assertTrue(
            whitelist_filter.startswith("/") and whitelist_filter.endswith("/"),
            f"Obsidian wymaga otoczenia RegExp ukośnikami /.../: {whitelist_filter}",
        )
        whitelist_re = re.compile(whitelist_filter[1:-1])
        self.assertIsNone(whitelist_re.search("AGENTS.md"))
        self.assertIsNone(whitelist_re.search("01 Skrzynka"))
        self.assertIsNone(whitelist_re.search("08 Zespół AI"))
        self.assertIsNone(whitelist_re.search("01 Skrzynka/notatka.md"))
        for hidden_root in ("LAB-Installer.bat", "LAB-Installer.command", "lab.config.toml", "GEMINI.md"):
            self.assertIsNotNone(whitelist_re.search(hidden_root), f"Powinno ukryć: {hidden_root}")

        # Weryfikacja bookmarks.json
        bkm = json.loads((obs_dir / "bookmarks.json").read_text(encoding="utf-8"))
        self.assertIn("items", bkm)
        self.assertGreaterEqual(len(bkm["items"]), 4)
        bookmark_paths = [item.get("path", "") for item in bkm["items"]]
        self.assertFalse(any("Dashboard LAB.md" in p for p in bookmark_paths))

        # 6. Dziewicza baza SQLite Kingi
        db_path = self.target / "07 Bazy Danych" / "lab_master.db"
        self.assertTrue(db_path.is_file())
        db_verify = verify_master_db(db_path)
        self.assertTrue(db_verify["valid"])
        self.assertEqual(db_verify["meta"]["instance_name"], "NEW_INSTANCE")

        # 7. Weryfikacja poprawności nowego lab.config.toml przez ConfigManager
        config_file = self.target / "lab.config.toml"
        self.assertTrue(config_file.is_file())
        cfg = ConfigManager(config_path=config_file, vault_root=self.target)
        self.assertEqual(cfg.system.instance_name, "NEW_INSTANCE")
        self.assertEqual(cfg.user.name, "Aleksander")
        self.assertEqual(cfg.user.call_sign, "Olek")
        self.assertEqual(cfg.presentation.theme_preset, "nord")

    def test_project_capsule_structure(self):
        result = install_project_capsule(
            target_dir=self.target,
            project_name="GUS-F01",
            user_name="Anna",
            theme_preset="tokyonight",
            coordinator_name="Adam",
            governance_name="Ada",
            skip_preflight=True,
            copy_engine=False,
        )
        self.assertTrue(result.success)
        self.assertIsNone(result.error_message)

        # 1. Sprawdzenie obecności 5 pokoi Kapsuły Projektowej
        capsule_rooms = [
            "01 Skrzynka",
            "02 Warsztat",
            "03 Projekty",
            "07 Bazy Danych",
            "08 Zespół AI",
        ]
        for r in capsule_rooms:
            room_p = self.target / r
            self.assertTrue(room_p.is_dir(), f"Brak katalogu pokoju kapsuły: {r}")

        # Pokoje wyłączone w profilu project nie mogą istnieć
        self.assertFalse((self.target / "04 Operacje").exists())
        self.assertFalse((self.target / "05 Baza Wiedzy").exists())
        self.assertFalse((self.target / "06 Zasoby").exists())

        # 2. Pliki zarządcze
        self.assertFalse((self.target / "02 Warsztat" / "Dashboard LAB.md").exists())
        self.assertTrue((self.target / "02 Warsztat" / "Dashboard Projektu.md").is_file())
        self.assertTrue((self.target / "03 Projekty" / "_Spis Projektów.md").is_file())
        self.assertFalse((self.target / "04 Operacje" / "_Spis Operacji.md").exists())
        self.assertTrue((self.target / "AGENTS.md").is_file())
        self.assertTrue((self.target / "07 Bazy Danych" / "lab_master.db").is_file())

        # 3. Weryfikacja konfiguracji TOML
        cfg = ConfigManager(config_path=self.target / "lab.config.toml", vault_root=self.target)
        self.assertEqual(len(cfg.rooms), 5)
        self.assertEqual(cfg.system.instance_name, "LAB-GUS-F01")

    def test_preflight_failure_blocks_installation(self):
        failing_report = PreflightReport(
            os_info="MockOS",
            python_version="3.9.0",
            items=[
                DiagnosticItem(name="Python Interpreter", category="critical", passed=False),
            ],
        )
        with patch("lab_core.installer.run_preflight_diagnostics", return_value=failing_report):
            options = InstallOptions(
                target_dir=self.target,
                skip_preflight=False,
            )
            installer = LabEngineInstaller(options)
            result = installer.run()

            self.assertFalse(result.success)
            self.assertIsNotNone(result.error_message)
            self.assertIn("Pre-flight check nie powiódł się", result.error_message)
            # Upewnij się, że nie utworzono plików
            self.assertFalse((self.target / "AGENTS.md").exists())

    def test_idempotence_and_force_flag(self):
        # Pierwsza instalacja
        install_lab_vault(target_dir=self.target, instance_name="IDEM_TEST", skip_preflight=True, copy_engine=False)
        test_file = self.target / "03 Projekty" / "_Spis Projektów.md"
        test_file.write_text("MOJA_ZMIANA", encoding="utf-8")

        # Druga instalacja bez force -> powinna pominąć plik
        res2 = install_lab_vault(target_dir=self.target, instance_name="IDEM_TEST", force=False, skip_preflight=True, copy_engine=False)
        self.assertTrue(res2.success)
        self.assertEqual(test_file.read_text(encoding="utf-8"), "MOJA_ZMIANA")
        self.assertTrue(any("_Spis Projektów.md" in s for s in res2.skipped_items))

        # Trzecia instalacja z force=True -> powinna nadpisać plik
        res3 = install_lab_vault(target_dir=self.target, instance_name="IDEM_TEST", force=True, skip_preflight=True, copy_engine=False)
        self.assertTrue(res3.success)
        self.assertNotEqual(test_file.read_text(encoding="utf-8"), "MOJA_ZMIANA")

    def test_role_markdown_personalizes_coordinator_and_owner(self):
        agents = {
            "coordinator": "Zenek",
            "auditor": "Ada",
            "researcher": "Klara",
            "engineer": "Maks",
            "designer": "Maja",
            "knowledge": "Edyta",
            "database_code": "Kinga",
        }
        res = install_lab_vault(
            target_dir=self.target,
            instance_name="ZEN_TEST",
            user_name="Marek",
            coordinator_name="Zenek",
            agent_names=agents,
            skip_preflight=True,
            copy_engine=True,
            run_smoke_check=False,
        )
        self.assertTrue(res.success)
        coord_md = (self.target / "08 Zespół AI" / "Role" / "Koordynator - Zenek" / "AGENT.md").read_text(encoding="utf-8")
        self.assertIn("name: Zenek", coord_md)
        self.assertIn("# Zenek – Koordynator Zespołu AI", coord_md)
        self.assertNotIn("name: Adam", coord_md)
        self.assertIn("Marek", coord_md)


class TestSetupLabCli(unittest.TestCase):
    """Test integracyjny wykonywalnego skryptu CLI setup_lab.py."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.target = Path(self.tmp_dir.name) / "CliVault"

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_setup_lab_cli_non_interactive(self):
        setup_script = _scripts_dir / "lab_core" / "setup.py"
        if not setup_script.is_file():
            setup_script = _root_dir / "lab_core" / "setup.py"
        self.assertTrue(setup_script.is_file())

        cmd = [
            sys.executable,
            str(setup_script),
            "--target-dir", str(self.target),
            "--name", "CLI_LAB",
            "--user", "Krzysztof",
            "--theme", "tokyonight",
            "--non-interactive",
            "--skip-preflight",
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 0, f"Błąd CLI: {proc.stderr}")
        self.assertIn("SUKCES", proc.stdout)
        self.assertTrue((self.target / "lab.config.toml").is_file())
        self.assertTrue((self.target / "07 Bazy Danych" / "lab_master.db").is_file())

    def test_lab_init_non_interactive_v3_and_qg1_icloud_guard(self):
        lab_init_script = _root_dir / "lab-init.py"
        self.assertTrue(lab_init_script.is_file())
        cmd = [
            sys.executable,
            str(lab_init_script),
            "--target-dir", str(self.target),
            "--name", "V3_LAB",
            "--user", "Marek",
            "--github",
            "--icloud",
            "--llm-provider", "claude",
            "--llm-model", "claude-sonnet-4-5",
            "--confirm-icloud-optimize-off",
            "--non-interactive",
            "--skip-preflight",
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 0, f"Błąd lab-init.py: {proc.stderr}")
        self.assertIn("v3.0.0", proc.stdout)
        self.assertIn("QG-1", proc.stdout)
        cfg_txt = (self.target / "lab.config.toml").read_text(encoding="utf-8")
        self.assertIn('version = "3.0.0"', cfg_txt)
        self.assertIn('provider = "claude"', cfg_txt)
        # QG-1 wymusza enabled = false w [vcs] przy icloud=True
        self.assertIn("enabled = false", cfg_txt)

    def test_force_creates_bak_backup_and_web_wizard_form(self):
        from lab_core.setup import _build_options_from_form, _render_wizard_html
        html_out = _render_wizard_html()
        self.assertIn("LAB – Konfiguracja własna", html_out)
        self.assertNotIn("3.0", html_out)

        opts = _build_options_from_form({
            "user_name": ["Ewa"],
            "instance_name": ["EwaVault"],
            "location_preset": ["__custom__"],
            "custom_location": [str(self.target.parent)],
            "github_enabled": ["yes"],
            "icloud_enabled": ["no"],
            "llm_provider": ["antigravity"],
        })
        self.assertEqual(opts.llm_model, "auto")
        res1 = LabEngineInstaller(opts).run()
        self.assertTrue(res1.success)
        cfg_txt = (opts.target_dir / "lab.config.toml").read_text(encoding="utf-8")
        self.assertIn('model = "auto"', cfg_txt)

        opts.force = True
        res2 = LabEngineInstaller(opts).run()
        self.assertTrue(res2.success)
        self.assertTrue((opts.target_dir / "lab.config.toml.bak").is_file())

    def test_web_wizard_sequential_steps_and_summary(self):
        from lab_core.setup import _render_result_html, _render_wizard_html
        from lab_core.installer import InstallResult

        html_out = _render_wizard_html()
        self.assertIn('data-step="1"', html_out)
        self.assertIn('data-step="12"', html_out)
        self.assertNotIn('data-step="13"', html_out)
        self.assertNotIn("f_llm_model", html_out)
        self.assertIn("Środowisko AI – wybór programu", html_out)
        self.assertIn("12. Podsumowanie przed instalacją", html_out)
        self.assertIn("confirm_icloud_optimize_off", html_out)
        self.assertIn("<h1>LAB – Konfiguracja własna</h1>", html_out)
        self.assertNotIn("3.0", html_out)
        self.assertIn("function isIcloudEnabled()", html_out)
        self.assertIn("function getVisibleSteps()", html_out)
        self.assertIn("if (codex && (i === 5 || i === 6)) continue;", html_out)
        self.assertIn("if (i === 6 && skipIcloudConfirm) continue;", html_out)
        self.assertIn('"Krok " + idx + " z " + visibleTotal', html_out)

        self.assertNotIn("Antigravity (wymaga .agents/hooks.json)", html_out)
        self.assertIn(">Antigravity</option>", html_out)

        res_html = _render_result_html(
            InstallResult(success=True, target_dir=self.target, instance_name="LAB", elapsed_seconds=0.1)
        )
        self.assertIn("<title>LAB – Wynik instalacji</title>", res_html)
        self.assertNotIn("3.0", res_html)
        self.assertNotIn("obsidian://open", res_html)
        self.assertIn("Open folder as vault", res_html)
        self.assertIn("Kopiuj ścieżkę sejfu", res_html)
        self.assertIn("Weryfikacja po instalacji:", res_html)
        self.assertNotIn("Post-Install Smoke Check", res_html)

    def test_icloud_blocks_venv_node_modules_and_placeholders(self):
        self.target.mkdir(parents=True, exist_ok=True)
        (self.target / ".venv").mkdir()
        (self.target / "node_modules").mkdir()
        res = LabEngineInstaller(
            InstallOptions(
                target_dir=self.target,
                icloud_enabled=True,
                skip_preflight=True,
                copy_engine=False,
            )
        ).run()
        self.assertFalse(res.success)
        self.assertIn(".venv", res.error_message or "")

        # Test placeholderów .icloud
        target2 = Path(self.tmp_dir.name) / "IcloudPlaceholderVault"
        target2.mkdir(parents=True, exist_ok=True)
        (target2 / ".note.md.icloud").write_text("placeholder", encoding="utf-8")
        res2 = LabEngineInstaller(
            InstallOptions(
                target_dir=target2,
                icloud_enabled=True,
                skip_preflight=True,
                copy_engine=False,
            )
        ).run()
        self.assertFalse(res2.success)
        self.assertIn(".icloud", res2.error_message or "")

    def test_antigravity_verifies_hooks_json(self):
        # Gdy copy_engine=True, hooks.json zostaje skopiowany i zwalidowany
        res = LabEngineInstaller(
            InstallOptions(
                target_dir=self.target,
                llm_provider="antigravity",
                skip_preflight=True,
                copy_engine=True,
            )
        ).run()
        self.assertTrue(res.success, msg=res.error_message)
        self.assertTrue((self.target / ".agents" / "hooks.json").is_file())

        # Uszkodzony JSON w hooks.json powinien zablokować wynik
        (self.target / ".agents" / "hooks.json").write_text("{bad json", encoding="utf-8")
        res_bad = LabEngineInstaller(
            InstallOptions(
                target_dir=self.target,
                llm_provider="antigravity",
                skip_preflight=True,
                copy_engine=False,
            )
        ).run()
        self.assertFalse(res_bad.success)
        self.assertIn("hooks.json", res_bad.error_message or "")


class TestConfigPortability(unittest.TestCase):
    """Quality Gate Ady: Testy deterministycznej przenośności konfiguracji (Zero Host-Paths)."""

    def test_vault_shellcommands_portability(self):
        sc_file = _root_dir / ".obsidian" / "plugins" / "obsidian-shellcommands" / "data.json"
        if not sc_file.is_file():
            self.skipTest("Brak wtyczki obsidian-shellcommands w skarbcu.")

        content = sc_file.read_text(encoding="utf-8")
        for bad in ("/Users/", "/home/", "C:\\Users", "C:/Users"):
            self.assertNotIn(bad, content, f"Wykryto prywatną ścieżkę konta '{bad}' w {sc_file}")

        data = json.loads(content)
        self.assertIsInstance(data.get("prompts"), list)
        for sc in data.get("shell_commands", []):
            cmd = sc.get("platform_specific_commands", {}).get("default", "")
            if "08 Zespół AI" in cmd or "set_theme.py" in cmd or "lab-export-pdf.py" in cmd:
                self.assertIn("{{vault_path}}", cmd, f"Komenda {sc.get('id')} nie używa {{vault_path}}")

    def test_capsule_template_portability(self):
        template_dir = _root_dir / "06 Zasoby" / "Szablony" / "LAB-Kapsula-Projektowa"
        if not template_dir.is_dir():
            self.skipTest("Brak folderu szablonu Kapsuły Projektowej.")

        from lab_core.capsule import assert_portability
        # Powinno przejść bez rzucania błędu
        assert_portability(template_dir)

    def test_assert_portability_catches_hardcoded_user_path(self):
        from lab_core.capsule import assert_portability
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test_config.json"
            p.write_text('{"path": "/Users/' + 'jan/Documents/Projekt"}', encoding="utf-8")
            with self.assertRaises(RuntimeError) as cm:
                assert_portability(Path(td))
            self.assertIn("Quality Gate FAILED", str(cm.exception))

    def test_launchers_support_root_and_payload_mode(self):
        cmd_txt = (_root_dir / "LAB-Installer.command").read_text(encoding="utf-8")
        bat_txt = (_root_dir / "LAB-Installer.bat").read_text(encoding="utf-8")
        self.assertIn("$SCRIPT_DIR/lab-init.py", cmd_txt)
        self.assertIn("$SCRIPT_DIR/.lab-payload/lab-init.py", cmd_txt)
        self.assertNotIn("3.0", cmd_txt)
        self.assertIn("%~dp0lab-init.py", bat_txt)
        self.assertIn("%~dp0.lab-payload\\lab-init.py", bat_txt)
        self.assertNotIn("3.0", bat_txt)

    def test_karta_startowa_clean_of_legacy_versions(self):
        docs_dir = _root_dir / "03 Projekty" / "PR-018 LAB Open Source"
        if not docs_dir.is_dir():
            docs_dir = _root_dir / "03 Projekty" / "_archiwum" / "PR-018 LAB Open Source"
        for fname in ("Karta_Startowa_LAB.md", "Karta_Startowa_LAB.html"):
            fpath = docs_dir / fname
            self.assertTrue(fpath.is_file(), f"Brak pliku {fpath}")
            txt = fpath.read_text(encoding="utf-8")
            self.assertNotIn("3.0", txt)
            self.assertNotIn("PR-018", txt)
            self.assertNotIn("Uruchom_Instalator", txt)
            self.assertIn("LAB-Installer.command", txt)
            self.assertIn("LAB-Installer.bat", txt)
            self.assertIn("Obsidian", txt)
            self.assertIn("Gatekeeper", txt)

    def test_codex_provider_generates_config_toml_and_passes_smoke_check(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "CodexTarget"
            res = LabEngineInstaller(
                InstallOptions(
                    target_dir=target,
                    instance_name="CODEX_LAB",
                    user_name="Jan",
                    llm_provider="codex",
                    llm_model="gpt-5.4",
                    skip_preflight=True,
                    copy_engine=False,
                    icloud_enabled=False,
                )
            ).run()
            self.assertTrue(res.success, f"Błąd instalacji codex: {res.error_message} / {res.smoke_check_details}")
            codex_cfg = target / ".codex" / "config.toml"
            self.assertTrue(codex_cfg.is_file())
            self.assertFalse((target / ".agents" / "hooks.json").exists())
            txt = codex_cfg.read_text(encoding="utf-8")
            self.assertIn("[[hooks.PreToolUse]]", txt)
            self.assertIn("pre_tool_guard.py", txt)
            self.assertIn("Codex config.toml: OK", res.smoke_check_details)
            lab_cfg = (target / "lab.config.toml").read_text(encoding="utf-8")
            self.assertIn('provider = "codex"', lab_cfg)
            self.assertIn('available_providers = ["antigravity", "claude", "codex"]', lab_cfg)

    def test_codex_rejects_icloud_path_and_icloud_flag(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "CodexTarget"
            res_flag = LabEngineInstaller(
                InstallOptions(
                    target_dir=target,
                    llm_provider="codex",
                    icloud_enabled=True,
                    confirm_icloud_optimize_off=True,
                    skip_preflight=True,
                    copy_engine=False,
                )
            ).run()
            self.assertFalse(res_flag.success)
            self.assertIn("iCloud", res_flag.error_message or "")

            icloud_path = Path(td) / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / "CODEX"
            res_path = LabEngineInstaller(
                InstallOptions(
                    target_dir=icloud_path,
                    llm_provider="codex",
                    icloud_enabled=False,
                    skip_preflight=True,
                    copy_engine=False,
                )
            ).run()
            self.assertFalse(res_path.success)
            self.assertIn("iCloud", res_path.error_message or "")

    def test_icloud_requires_confirm_optimize_off_on_macos(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "IcloudTarget"
            res = LabEngineInstaller(
                InstallOptions(
                    target_dir=target,
                    icloud_enabled=True,
                    confirm_icloud_optimize_off=False,
                    skip_preflight=True,
                    copy_engine=False,
                )
            ).run()
            if sys.platform == "darwin":
                self.assertFalse(res.success)
                self.assertIn("Optimize Mac Storage", res.error_message or "")
            else:
                self.assertTrue(res.success)

    def test_smoke_check_hard_assertions(self):
        from lab_core.installer import run_post_install_smoke_check

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "SmokeTarget"
            res = LabEngineInstaller(
                InstallOptions(
                    target_dir=target,
                    llm_provider="codex",
                    skip_preflight=True,
                    copy_engine=False,
                )
            ).run()
            self.assertTrue(res.success)

            # Usuń .obsidian/appearance.json -> Smoke Check musi zwrócić FAIL
            (target / ".obsidian" / "appearance.json").unlink()
            ok1, det1 = run_post_install_smoke_check(target, check_bootstrap=False, llm_provider="codex")
            self.assertFalse(ok1)
            self.assertTrue(any("appearance.json" in d and "FAIL" in d for d in det1))

            # Usuń .codex/config.toml -> Smoke Check musi zwrócić FAIL dla codex
            (target / ".codex" / "config.toml").unlink()
            ok2, det2 = run_post_install_smoke_check(target, check_bootstrap=False, llm_provider="codex")
            self.assertFalse(ok2)
            self.assertTrue(any("Codex config.toml: FAIL" in d for d in det2))

            # Brak session_bootstrap.py przy check_bootstrap=True -> FAIL
            ok3, det3 = run_post_install_smoke_check(target, check_bootstrap=True, llm_provider="claude")
            self.assertFalse(ok3)
            self.assertTrue(any("session_bootstrap: FAIL" in d for d in det3))

    def test_update_engine_preserves_user_data_and_updates_scripts_and_codex(self):
        import sqlite3
        import zipfile
        from lab_core.installer import update_engine

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            vault = tmp_path / "CodexVault"
            res_inst = LabEngineInstaller(
                InstallOptions(
                    target_dir=vault,
                    llm_provider="codex",
                    skip_preflight=True,
                    copy_engine=True,
                )
            ).run()
            self.assertTrue(res_inst.success, res_inst.error_message)

            # Dane użytkownika, które NIGDY nie mogą zostać naruszone
            cfg_path = vault / "lab.config.toml"
            cfg_text = cfg_path.read_text(encoding="utf-8") + "\n# CUSTOM_USER_MARKER\n"
            cfg_path.write_text(cfg_text, encoding="utf-8")

            user_note = vault / "02 Warsztat" / "MojaNotatkaUzytkownika.md"
            user_note.write_text("---\ntype: note\n---\n# Prywatna myśl\n", encoding="utf-8")
            inbox_note = vault / "01 Skrzynka" / "inbox_item.md"
            inbox_note.write_text("Surowy zapis\n", encoding="utf-8")

            db_path = vault / "07 Bazy Danych" / "lab_master.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE IF NOT EXISTS _user_marker (val TEXT);")
            conn.execute("INSERT INTO _user_marker (val) VALUES ('zachowano');")
            conn.commit()
            conn.close()

            # Przestarzałe pliki silnika i .codex/config.toml do nadpisania
            target_telemetry = vault / "08 Zespół AI" / "Skrypty" / "lab_core" / "telemetry.py"
            target_telemetry.write_text("# OLD TELEMETRY\n", encoding="utf-8")
            codex_cfg = vault / ".codex" / "config.toml"
            codex_cfg.write_text("# OLD CODEX CONFIG\n", encoding="utf-8")

            # Zbuduj paczkę ZIP (jak LAB-Installer.zip z .lab-payload/)
            zip_path = tmp_path / "LAB-Installer.zip"
            src_skrypty = Path(__file__).resolve().parent.parent
            src_hooks = src_skrypty.parent.parent / ".agents" / "hooks.json"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in src_skrypty.rglob("*"):
                    if not p.is_file():
                        continue
                    if any(part in {"__pycache__", ".pytest_cache"} for part in p.parts) or p.suffix == ".pyc":
                        continue
                    rel = p.relative_to(src_skrypty)
                    zf.write(p, arcname=f".lab-payload/08 Zespół AI/Skrypty/{rel.as_posix()}")
                if src_hooks.is_file():
                    zf.write(src_hooks, arcname=".lab-payload/.agents/hooks.json")

            upd = update_engine(vault_root=vault, payload_source=zip_path, run_smoke_check=True)
            self.assertTrue(upd.success, upd.error_message or upd.smoke_check_output)
            self.assertTrue(upd.smoke_check_passed)
            self.assertIn("08 Zespół AI/Skrypty/lab_core/telemetry.py", upd.updated_items)
            self.assertIn(".codex/config.toml", upd.updated_items)
            self.assertTrue((vault / ".codex" / "config.toml.bak").is_file())
            self.assertIn("pre_tool_guard.py", codex_cfg.read_text(encoding="utf-8"))
            self.assertNotIn("# OLD TELEMETRY", target_telemetry.read_text(encoding="utf-8"))

            # Weryfikacja nienaruszalności danych użytkownika i lab.config.toml
            self.assertIn("# CUSTOM_USER_MARKER", cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(user_note.read_text(encoding="utf-8"), "---\ntype: note\n---\n# Prywatna myśl\n")
            self.assertEqual(inbox_note.read_text(encoding="utf-8"), "Surowy zapis\n")
            conn2 = sqlite3.connect(str(db_path))
            row = conn2.execute("SELECT val FROM _user_marker;").fetchone()
            conn2.close()
            self.assertEqual(row, ("zachowano",))
            self.assertEqual(upd.deprecation_warnings, [])

    def test_update_engine_warns_on_deprecated_artifacts_without_modifying_them(self):
        import io
        import zipfile
        from contextlib import redirect_stdout
        from lab_core.installer import main as installer_main, update_engine

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            vault = tmp_path / "LegacyVault"
            res_inst = LabEngineInstaller(
                InstallOptions(
                    target_dir=vault,
                    skip_preflight=True,
                    copy_engine=True,
                )
            ).run()
            self.assertTrue(res_inst.success, res_inst.error_message)

            # Dodaj wycofane pliki i katalog w 02 Warsztat/
            ws_dir = vault / "02 Warsztat"
            dash_file = ws_dir / "Dashboard LAB.md"
            dash_file.write_text("# Stary Dashboard\n", encoding="utf-8")
            tools_file = ws_dir / "Narzędziownia.md"
            tools_file.write_text("# Stara Narzędziownia\n", encoding="utf-8")
            ws_scripts = ws_dir / "Skrypty"
            ws_scripts.mkdir(parents=True, exist_ok=True)
            (ws_scripts / "README.md").write_text("# Skrypty\n", encoding="utf-8")

            # Dodaj przestarzałe klucze w lab.config.toml
            cfg_path = vault / "lab.config.toml"
            cfg_text = cfg_path.read_text(encoding="utf-8")
            cfg_text = cfg_text.replace(
                '[storage.code_layout]\ncanonical_engine = "08 Zespół AI/Skrypty"',
                '[storage.code_layout]\ncanonical_engine = "08 Zespół AI/Skrypty"\nworkshop_tools = "02 Warsztat/Skrypty"',
            )
            cfg_text = cfg_text.replace(
                '[rooms.r02_workshop]\nid = "r02_workshop"',
                '[rooms.r02_workshop]\nid = "r02_workshop"',
            ).replace(
                'path = "02 Warsztat"\ncolor = "#d19a66"',
                'path = "02 Warsztat"\ncolor = "#d19a66"\nentry_file = "Dashboard LAB.md"',
            )
            cfg_path.write_text(cfg_text, encoding="utf-8")

            # Zbuduj paczkę ZIP
            zip_path = tmp_path / "LAB-Installer.zip"
            src_skrypty = Path(__file__).resolve().parent.parent
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in src_skrypty.rglob("*"):
                    if not p.is_file() or any(part in {"__pycache__", ".pytest_cache"} for part in p.parts) or p.suffix == ".pyc":
                        continue
                    rel = p.relative_to(src_skrypty)
                    zf.write(p, arcname=f".lab-payload/08 Zespół AI/Skrypty/{rel.as_posix()}")

            upd = update_engine(vault_root=vault, payload_source=zip_path, run_smoke_check=False)
            self.assertTrue(upd.success, upd.error_message)
            self.assertEqual(len(upd.deprecation_warnings), 5)
            joined = "\n".join(upd.deprecation_warnings)
            self.assertIn("Dashboard LAB.md", joined)
            self.assertIn("Narzędziownia.md", joined)
            self.assertIn("02 Warsztat/Skrypty/", joined)
            self.assertIn("workshop_tools", joined)
            self.assertIn('entry_file = "Dashboard LAB.md"', joined)

            # Weryfikacja nienaruszalności plików użytkownika i lab.config.toml
            self.assertTrue(dash_file.is_file())
            self.assertEqual(dash_file.read_text(encoding="utf-8"), "# Stary Dashboard\n")
            self.assertTrue(tools_file.is_file())
            self.assertTrue(ws_scripts.is_dir())
            self.assertEqual(cfg_path.read_text(encoding="utf-8"), cfg_text)

            # Weryfikacja wypisu CLI w installer.main()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = installer_main(["--update", "--vault-root", str(vault), "--payload", str(zip_path), "--no-smoke-check"])
            self.assertEqual(rc, 0)
            cli_out = buf.getvalue()
            self.assertIn("Wykryto wycofane elementy", cli_out)
            self.assertIn("Dashboard LAB.md", cli_out)

    def test_update_engine_no_deprecation_warnings_on_clean_vault(self):
        import zipfile
        from lab_core.installer import update_engine

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            vault = tmp_path / "CleanVault"
            res_inst = LabEngineInstaller(
                InstallOptions(
                    target_dir=vault,
                    skip_preflight=True,
                    copy_engine=True,
                )
            ).run()
            self.assertTrue(res_inst.success, res_inst.error_message)

            zip_path = tmp_path / "LAB-Installer.zip"
            src_skrypty = Path(__file__).resolve().parent.parent
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in src_skrypty.rglob("*"):
                    if not p.is_file() or any(part in {"__pycache__", ".pytest_cache"} for part in p.parts) or p.suffix == ".pyc":
                        continue
                    rel = p.relative_to(src_skrypty)
                    zf.write(p, arcname=f".lab-payload/08 Zespół AI/Skrypty/{rel.as_posix()}")

            upd = update_engine(vault_root=vault, payload_source=zip_path, run_smoke_check=False)
            self.assertTrue(upd.success, upd.error_message)
            self.assertEqual(upd.deprecation_warnings, [])

    def test_lab_init_bridge_import_succeeds(self):
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[3]
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import lab_init; assert hasattr(lab_init, 'init_environment'); assert not hasattr(lab_init, 'generate_workshop_entry')",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"Błąd importu lab_init: {proc.stderr}")

    def test_update_launchers_and_cli_templates(self):
        import ast
        import os
        from lab_core.config import ConfigManager
        from lab_core.constants import RULE8_REQUIRED_PHRASES
        from lab_core.templates import generate_agents_contract

        repo_root = Path(__file__).resolve().parents[3]
        prod_dir = repo_root / "03 Projekty" / "PR-018 LAB Open Source" / "Produkt"
        if not prod_dir.is_dir():
            prod_dir = repo_root / "03 Projekty" / "_archiwum" / "PR-018 LAB Open Source" / "Produkt"
        for base in (repo_root, prod_dir):
            cmd_f = base / "LAB-Update.command"
            bat_f = base / "LAB-Update.bat"
            self.assertTrue(cmd_f.is_file(), f"Brak {cmd_f}")
            self.assertTrue(bat_f.is_file(), f"Brak {bat_f}")
            cmd_txt = cmd_f.read_text(encoding="utf-8")
            self.assertIn("https://github.com/clazz2045/LAB/releases/latest/download/LAB-Installer.zip", cmd_txt)
            bat_txt = bat_f.read_text(encoding="utf-8")
            self.assertIn("https://github.com/clazz2045/LAB/releases/latest/download/LAB-Installer.zip", bat_txt)
            lines = bat_txt.splitlines()
            idx = lines.index("### PYTHON_BOOTSTRAP ###") + 1
            ast.parse("\n".join(lines[idx:]))
            if os.name == "posix":
                self.assertTrue(bool(cmd_f.stat().st_mode & 0o111), f"{cmd_f} musi być wykonywalny")

        cfg = ConfigManager(vault_root=repo_root)
        agents_md = generate_agents_contract(cfg)
        for phrase in RULE8_REQUIRED_PHRASES:
            self.assertIn(phrase, agents_md)
        self.assertIn("checkpoint.py", agents_md)
        self.assertIn("session_bootstrap.py", agents_md)
        self.assertIn("check_quality.py", agents_md)
        self.assertIn("Codex CLI", agents_md)
        self.assertIn("zrób checkpoint", agents_md)

    def test_shellcommands_theme_scripts_exist_and_run_from_external_cwd(self):
        import subprocess
        from lab_core.themes import THEME_PRESETS

        sc_file = _root_dir / ".obsidian" / "plugins" / "obsidian-shellcommands" / "data.json"
        if not sc_file.is_file():
            self.skipTest("Brak wtyczki obsidian-shellcommands w skarbcu.")

        data = json.loads(sc_file.read_text(encoding="utf-8"))
        theme_cmds = [
            sc for sc in data.get("shell_commands", [])
            if str(sc.get("id", "")).startswith("lab-theme-")
        ]
        self.assertGreater(len(theme_cmds), 0)
        themes_script = _root_dir / "08 Zespół AI" / "Skrypty" / "lab_core" / "themes.py"
        self.assertTrue(themes_script.is_file())

        for sc in theme_cmds:
            theme_key = sc["id"].removeprefix("lab-theme-")
            self.assertIn(theme_key, THEME_PRESETS)
            cmd_str = sc.get("platform_specific_commands", {}).get("default", "")
            self.assertIn("08 Zespół AI/Skrypty/lab_core/themes.py", cmd_str)
            self.assertNotIn("set_theme.py", cmd_str)

        with tempfile.TemporaryDirectory() as tmp_vault, tempfile.TemporaryDirectory() as ext_cwd:
            vault = Path(tmp_vault)
            src_cfg = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            (vault / "lab.config.toml").write_text(src_cfg, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(themes_script), "tokyonight", "--vault-root", str(vault)],
                cwd=ext_cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            css_file = vault / ".obsidian" / "snippets" / "lab-design-tokens.css"
            self.assertTrue(css_file.is_file())
            self.assertIn("Tokyo Night", css_file.read_text(encoding="utf-8"))

    def test_visual_configurator_html_uses_canonical_theme_script(self):
        html_file = _root_dir / "07 Bazy Danych" / "Dashboards" / "Konfigurator_Wizualny_LAB.html"
        if not html_file.is_file():
            self.skipTest("Brak pliku Konfigurator_Wizualny_LAB.html")
        html_txt = html_file.read_text(encoding="utf-8")
        self.assertIn("obsidian-shellcommands:shell-command-lab-theme-", html_txt)
        self.assertIn("08 Zespół AI/Skrypty/lab_core/themes.py", html_txt)
        self.assertNotIn("set_theme.py", html_txt)

    def test_set_theme_negative_nonexistent_via_import(self):
        from lab_core.themes import set_theme

        with tempfile.TemporaryDirectory() as tmp_vault:
            rc = set_theme("nonexistent_theme_xyz", vault_root=Path(tmp_vault))
            self.assertEqual(rc, 1)

    def test_build_visual_configurator_uses_instance_name_and_syncs_appearance(self):
        from lab_core.themes import build_visual_configurator, set_theme

        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            cfg_txt = cfg_txt.replace('instance_name = "LAB"', 'instance_name = "TestVault"', 1)
            cfg_txt = cfg_txt.replace('theme_mode = "system"', 'theme_mode = "light"', 1)
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")
            (vault / ".obsidian").mkdir(parents=True, exist_ok=True)
            (vault / ".obsidian" / "appearance.json").write_text(
                json.dumps({"theme": "system", "enabledCssSnippets": []}),
                encoding="utf-8",
            )

            out_html = build_visual_configurator(vault_root=vault)
            self.assertEqual(out_html.name, "Konfigurator_Wizualny_TestVault.html")
            self.assertTrue(out_html.is_file())
            html_txt = out_html.read_text(encoding="utf-8")
            self.assertIn('"TestVault"', html_txt)
            self.assertIn("Shell commands: TestVault: Motyw", html_txt)
            self.assertNotIn("Shell commands: LAB: Motyw", html_txt)
            self.assertIn("08 Zespół AI/Skrypty/lab_core/themes.py", html_txt)
            self.assertNotIn("set_theme.py", html_txt)

            rc = set_theme("tokyonight", vault_root=vault)
            self.assertEqual(rc, 0)
            updated_cfg = (vault / "lab.config.toml").read_text(encoding="utf-8")
            self.assertIn('theme_mode = "dark"', updated_cfg)
            app_data = json.loads((vault / ".obsidian" / "appearance.json").read_text(encoding="utf-8"))
            self.assertEqual(app_data["theme"], "obsidian")
            self.assertIn("lab-design-tokens", app_data["enabledCssSnippets"])

    def test_list_themes_uses_dynamic_instance_name(self):
        import contextlib
        import io
        from lab_core.themes import list_themes

        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            cfg_txt = cfg_txt.replace('instance_name = "LAB"', 'instance_name = "Fabryka"', 1)
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                list_themes(vault_root=vault)
            output = buf.getvalue()
            self.assertIn("DOSTĘPNE MOTYWY DESIGN SYSTEMU Fabryka (Framework PZW):", output)
            self.assertNotIn("DESIGN SYSTEMU LAB", output)

    def test_set_theme_system_mode_preserves_palettes_and_generates_split_css(self):
        from lab_core.themes import set_theme

        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")
            (vault / ".obsidian").mkdir(parents=True, exist_ok=True)
            (vault / ".obsidian" / "appearance.json").write_text(
                json.dumps({"theme": "obsidian", "enabledCssSnippets": []}),
                encoding="utf-8",
            )

            self.assertEqual(set_theme("dawn", vault_root=vault, mode="system"), 0)
            self.assertEqual(set_theme("dracula", vault_root=vault, mode="auto"), 0)
            self.assertEqual(set_theme(None, vault_root=vault, mode="system"), 0)

            updated_cfg = (vault / "lab.config.toml").read_text(encoding="utf-8")
            self.assertIn('theme_mode = "system"', updated_cfg)
            self.assertIn('theme_preset_light = "dawn"', updated_cfg)
            self.assertIn('theme_preset_dark = "dracula"', updated_cfg)

            app_data = json.loads((vault / ".obsidian" / "appearance.json").read_text(encoding="utf-8"))
            self.assertEqual(app_data["theme"], "system")
            self.assertIn("lab-design-tokens", app_data["enabledCssSnippets"])

            css_txt = (vault / ".obsidian" / "snippets" / "lab-design-tokens.css").read_text(encoding="utf-8")
            self.assertIn("body.theme-light, .theme-light {", css_txt)
            self.assertIn("body.theme-dark, .theme-dark {", css_txt)
            self.assertNotIn("body, body.theme-light, body.theme-dark", css_txt)

    def test_set_theme_cli_mode_system_and_negative_edge_cases(self):
        from lab_core.themes import set_theme

        themes_script = _root_dir / "08 Zespół AI" / "Skrypty" / "lab_core" / "themes.py"
        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")
            (vault / ".obsidian").mkdir(parents=True, exist_ok=True)
            (vault / ".obsidian" / "appearance.json").write_text(
                json.dumps({"theme": "moonstone", "enabledCssSnippets": []}),
                encoding="utf-8",
            )

            proc = subprocess.run(
                [sys.executable, str(themes_script), "--mode", "system", "--vault-root", str(vault)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('theme_mode = "system"', (vault / "lab.config.toml").read_text(encoding="utf-8"))
            app_data = json.loads((vault / ".obsidian" / "appearance.json").read_text(encoding="utf-8"))
            self.assertEqual(app_data["theme"], "system")

            # Test negatywny i brzegowy: nieznany tryb oraz brak argumentów
            self.assertEqual(set_theme("tokyonight", vault_root=vault, mode="invalid_mode"), 1)
            self.assertEqual(set_theme(None, vault_root=vault, mode=None), 1)
            self.assertIn('theme_mode = "system"', (vault / "lab.config.toml").read_text(encoding="utf-8"))

    def test_set_theme_preserves_system_mode_without_flag_and_configurator_pair(self):
        from lab_core.themes import build_visual_configurator, set_theme

        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")
            (vault / ".obsidian").mkdir(parents=True, exist_ok=True)
            (vault / ".obsidian" / "appearance.json").write_text(
                json.dumps({"theme": "obsidian", "enabledCssSnippets": []}),
                encoding="utf-8",
            )

            self.assertEqual(set_theme(None, vault_root=vault, mode="system"), 0)
            self.assertEqual(set_theme("terracotta-light", vault_root=vault), 0)
            self.assertEqual(set_theme("oceanic-dark", vault_root=vault), 0)

            updated_cfg = (vault / "lab.config.toml").read_text(encoding="utf-8")
            self.assertIn('theme_mode = "system"', updated_cfg)
            self.assertIn('theme_preset_light = "terracotta-light"', updated_cfg)
            self.assertIn('theme_preset_dark = "oceanic-dark"', updated_cfg)

            app_data = json.loads((vault / ".obsidian" / "appearance.json").read_text(encoding="utf-8"))
            self.assertEqual(app_data["theme"], "system")

            out_html = build_visual_configurator(vault_root=vault)
            html_txt = out_html.read_text(encoding="utf-8")
            self.assertIn("let themeMode =", html_txt)
            self.assertIn("let activeLightKey =", html_txt)
            self.assertIn("let activeDarkKey =", html_txt)
            self.assertIn('"terracotta-light"', html_txt)
            self.assertIn('"oceanic-dark"', html_txt)

            self.assertEqual(set_theme("tokyonight", vault_root=vault, mode="dark"), 0)
            static_cfg = (vault / "lab.config.toml").read_text(encoding="utf-8")
            self.assertIn('theme_mode = "dark"', static_cfg)
            static_app = json.loads((vault / ".obsidian" / "appearance.json").read_text(encoding="utf-8"))
            self.assertEqual(static_app["theme"], "obsidian")

    def test_editorial_expressive_presets_and_wcag_aa_contrast(self):
        from lab_core.themes import THEME_PRESETS, wcag_contrast_ratio

        new_presets = (
            "terracotta-light",
            "terracotta-dark",
            "swiss-light",
            "swiss-dark",
            "oceanic-light",
            "oceanic-dark",
            "bauhaus-light",
            "bauhaus-dark",
        )
        self.assertGreaterEqual(len(THEME_PRESETS), 26)
        for key in new_presets:
            self.assertIn(key, THEME_PRESETS, f"Brak presetu: {key}")
            preset = THEME_PRESETS[key]
            self.assertIn("accent_secondary", preset)
            for status_key in ("status_success", "status_warning", "status_error", "status_info"):
                self.assertIn(status_key, preset)

            ratio_canvas = wcag_contrast_ratio(preset["text_primary"], preset["canvas"])
            ratio_surface1 = wcag_contrast_ratio(preset["text_primary"], preset["surface1"])
            self.assertGreaterEqual(
                ratio_canvas,
                4.5,
                f"Preset {key}: zbyt niski kontrast text_primary vs canvas ({ratio_canvas:.2f})",
            )
            self.assertGreaterEqual(
                ratio_surface1,
                4.5,
                f"Preset {key}: zbyt niski kontrast text_primary vs surface1 ({ratio_surface1:.2f})",
            )

    def test_extended_accent_and_status_tokens_emission_in_css(self):
        from lab_core.themes import generate_design_tokens_css, set_theme

        with tempfile.TemporaryDirectory() as tmp_vault:
            vault = Path(tmp_vault)
            cfg_txt = (_root_dir / "lab.config.toml").read_text(encoding="utf-8")
            (vault / "lab.config.toml").write_text(cfg_txt, encoding="utf-8")
            (vault / ".obsidian").mkdir(parents=True, exist_ok=True)
            (vault / ".obsidian" / "appearance.json").write_text(
                json.dumps({"theme": "system", "enabledCssSnippets": []}),
                encoding="utf-8",
            )

            # Nowy preset z jawnymi tokenami
            self.assertEqual(set_theme("terracotta-light", vault_root=vault, mode="light"), 0)
            css_new = (vault / ".obsidian" / "snippets" / "lab-design-tokens.css").read_text(encoding="utf-8")
            for token in (
                "--lab-accent-secondary: #2f6f62",
                "--lab-status-success:",
                "--lab-status-warning:",
                "--lab-status-error:",
                "--lab-status-info:",
            ):
                self.assertIn(token, css_new)

            # Stary preset bez jawnych status_* i accent_secondary -> bezpieczne wartości domyślne
            self.assertEqual(set_theme("tokyonight", vault_root=vault, mode="dark"), 0)
            cfg_obj = ConfigManager(config_path=vault / "lab.config.toml", vault_root=vault)
            css_legacy = generate_design_tokens_css(cfg_obj)
            for token in (
                "--lab-accent-secondary:",
                "--lab-status-success:",
                "--lab-status-warning:",
                "--lab-status-error:",
                "--lab-status-info:",
            ):
                self.assertIn(token, css_legacy)

            # Callouty w @media print nie używają zahardkodowanych kolorów #fffbeb / #d97706 / #fef2f2 / #dc2626
            for hard_hex in ("#fffbeb", "#d97706", "#fef2f2", "#dc2626"):
                self.assertNotIn(hard_hex, css_legacy)

    def test_wcag_contrast_ratio_negative_cases(self):
        from lab_core.themes import wcag_contrast_ratio

        low_contrast = wcag_contrast_ratio("#808080", "#8c8c8c")
        self.assertLess(low_contrast, 4.5)

        for bad_hex in ("invalid", "#12", "#zzzzzz", ""):
            with self.assertRaises(ValueError):
                wcag_contrast_ratio(bad_hex, "#ffffff")

    def test_variant_b_entrypoints_env_settings_and_role_personalization(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "FabrykaVault"
            result = install_lab_vault(
                target_dir=target,
                instance_name="Fabryka",
                user_name="Janek",
                call_sign="Jan",
                theme_preset="dawn",
                coordinator_name="Adam",
                governance_name="Ada",
                skip_preflight=True,
                copy_engine=True,
            )
            self.assertTrue(result.success, f"Instalacja nie powiodła się: {result.error_message}")

            # 1. Lekkie wskaźniki CLAUDE.md i GEMINI.md (3-6 linii, odsyłacz do AGENTS.md, dynamiczny instance_name)
            for filename in ("CLAUDE.md", "GEMINI.md"):
                entry_path = target / filename
                self.assertTrue(entry_path.is_file(), f"Brak pliku {filename}")
                lines = entry_path.read_text(encoding="utf-8").splitlines()
                self.assertGreaterEqual(len(lines), 3, f"{filename} jest zbyt krótki")
                self.assertLessEqual(len(lines), 6, f"{filename} jest zbyt długi")
                content = "\n".join(lines)
                self.assertIn("Fabryka", content)
                self.assertIn("AGENTS.md", content)

            # 2. Bazowe konfiguracje .claude/settings.json i .gemini/settings.json
            claude_cfg_path = target / ".claude" / "settings.json"
            self.assertTrue(claude_cfg_path.is_file())
            claude_cfg = json.loads(claude_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(claude_cfg["env"]["DISABLE_TELEMETRY"], "1")
            self.assertEqual(claude_cfg["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
            self.assertIn("Read(.env*)", claude_cfg["permissions"]["deny"])
            self.assertFalse((target / ".claude" / "launch.json").exists())

            gemini_cfg_path = target / ".gemini" / "settings.json"
            self.assertTrue(gemini_cfg_path.is_file())
            gemini_cfg = json.loads(gemini_cfg_path.read_text(encoding="utf-8"))
            self.assertFalse(gemini_cfg["privacy"]["usageStatisticsEnabled"])
            self.assertFalse(gemini_cfg["telemetry"]["enabled"])
            self.assertFalse(gemini_cfg["telemetry"]["logPrompts"])

            # 3. Personalizacja instance_name w Role/*/AGENT.md bez uszkodzenia nazw technicznych
            kinga_md = (target / "08 Zespół AI" / "Role" / "Bazy Danych - Kinga" / "AGENT.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Konstytucją Fabryka", kinga_md)
            self.assertIn("Twarde reguły Fabryka", kinga_md)

            maja_md = (target / "08 Zespół AI" / "Role" / "Design - Maja" / "AGENT.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Fabryka Internal", maja_md)
            self.assertIn("lab-obsidian-ui", maja_md)
            self.assertIn("lab.config.toml", maja_md)

            ada_md = (target / "08 Zespół AI" / "Role" / "Audytor - Ada" / "AGENT.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("_Księga Governance LAB.md", ada_md)

    def test_personalize_role_markdown_instance_name_boundaries(self):
        from lab_core.installer import _personalize_role_markdown

        sample = (
            "Środowisko LAB korzysta z lab_core, lab.config.toml, lab_master.db, "
            "lab-obsidian-ui, LAB-Installer.command oraz _Księga Governance LAB.md. "
            "Twarde reguły LAB mają pierwszeństwo."
        )
        out = _personalize_role_markdown(sample, {}, "Marek", instance_name="Fabryka")
        self.assertIn("Środowisko Fabryka", out)
        self.assertIn("Twarde reguły Fabryka", out)
        for preserved in (
            "lab_core",
            "lab.config.toml",
            "lab_master.db",
            "lab-obsidian-ui",
            "LAB-Installer.command",
            "_Księga Governance LAB.md",
        ):
            self.assertIn(preserved, out)

    def test_copy_engine_components_hooks_dynamic_ai_room_path(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "CustomRoomVault"
            cfg_toml = generate_initial_config_toml(instance_name="Fabryka", user_name="Jan")
            cfg_toml = cfg_toml.replace('path = "08 Zespół AI"', 'path = "08 Sztab AI"')
            target.mkdir(parents=True, exist_ok=True)
            (target / "lab.config.toml").write_text(cfg_toml, encoding="utf-8")

            cfg_mgr = ConfigManager(config_path=target / "lab.config.toml", vault_root=target)
            opts = InstallOptions(
                target_dir=target,
                instance_name="Fabryka",
                user_name="Jan",
                skip_preflight=True,
                copy_engine=True,
            )
            installer = LabEngineInstaller(opts)
            installer._copy_engine_components(cfg_mgr)

            hooks_file = target / ".agents" / "hooks.json"
            self.assertTrue(hooks_file.is_file())
            hooks_txt = hooks_file.read_text(encoding="utf-8")
            json.loads(hooks_txt)
            self.assertIn("08 Sztab AI/Skrypty/", hooks_txt)
            self.assertNotIn("08 Zespół AI/Skrypty/", hooks_txt)


if __name__ == "__main__":
    unittest.main()
