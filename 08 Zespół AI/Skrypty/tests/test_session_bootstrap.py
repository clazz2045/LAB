#!/usr/bin/env python3
"""test_session_bootstrap.py - Testy jednostkowe procedury session_bootstrap.py (LAB 3.0)

Standard:
- 100% Python Standard Library (unittest, tempfile, json, pathlib, subprocess, sys).
- Testowanie stanów: READY, ATTENTION, BROKEN (Circuit Breaker).
- Testowanie wyjścia JSON oraz CLI.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Blokada tworzenia bytecode __pycache__
sys.dont_write_bytecode = True

_script_dir = Path(__file__).resolve().parent.parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from lab_core.schema import get_master_db_connection, init_master_db
from session_bootstrap import SessionBootstrap, format_text_output


class TestSessionBootstrap(unittest.TestCase):
    """Zestaw testów jednostkowych mechanizmu bootstrapu sesji."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.vault_root = Path(self.tmp.name).resolve()

        # Utwórz strukturę 8 pokoi
        self.rooms = [
            "01 Skrzynka",
            "02 Warsztat",
            "03 Projekty",
            "04 Operacje",
            "05 Baza Wiedzy",
            "06 Zasoby",
            "07 Bazy Danych",
            "08 Zespół AI",
        ]
        for r in self.rooms:
            (self.vault_root / r).mkdir(parents=True, exist_ok=True)

        # Skopiuj pełny, kanoniczny lab.config.toml do skarbca testowego
        real_config_path = Path(_script_dir).parent.parent / "lab.config.toml"
        real_config = real_config_path.read_text(encoding="utf-8")
        (self.vault_root / "lab.config.toml").write_text(real_config, encoding="utf-8")

        # Pliki zarządcze
        (self.vault_root / "03 Projekty" / "_Spis Projektów.md").write_text("# Spis Projektów\n", encoding="utf-8")
        (self.vault_root / "04 Operacje" / "_Spis Operacji.md").write_text("# Spis Operacji\n", encoding="utf-8")

        real_agents = (Path(_script_dir).parent.parent / "AGENTS.md").read_text(encoding="utf-8")
        (self.vault_root / "AGENTS.md").write_text(real_agents, encoding="utf-8")

        real_hooks = Path(_script_dir).parent.parent / ".agents" / "hooks.json"
        if real_hooks.is_file():
            (self.vault_root / ".agents").mkdir(parents=True, exist_ok=True)
            (self.vault_root / ".agents" / "hooks.json").write_text(real_hooks.read_text(encoding="utf-8"), encoding="utf-8")

        real_ai_room = Path(_script_dir).parent
        real_roles = real_ai_room / "Role"
        if real_roles.is_dir():
            shutil.copytree(real_roles, self.vault_root / "08 Zespół AI" / "Role")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_bootstrap_ready_state(self) -> None:
        """Stan READY: czysta skrzynka, obecne pliki zarządcze i brak błędów jakościowych."""
        bootstrap = SessionBootstrap(vault_root=self.vault_root)
        res = bootstrap.run()

        self.assertEqual(res["inbox_count"], 0)
        self.assertEqual(res["inbox_items"], [])
        self.assertIn("Agenda Robocza.md", res["agenda_file"])
        self.assertIn("telemetry_statusline", res)
        self.assertRegex(res["telemetry_statusline"], r"🧠\s*\d+(?:\.\d+)?k?\s*/\s*250k\s*\(\d+(?:\.\d+)?%\)")
        self.assertIn(res["status"], {"READY", "ATTENTION"})
        if res["quality_status"] == "OK":
            self.assertEqual(res["status"], "READY")
        self.assertIsNone(res["ticket"])

    def test_bootstrap_attention_on_inbox_items(self) -> None:
        """Stan ATTENTION: elementy w skrzynce wymagające drenażu (drain-to-zero)."""
        (self.vault_root / "01 Skrzynka" / "Notatka1.md").write_text("Test", encoding="utf-8")
        (self.vault_root / "01 Skrzynka" / "Artykul.pdf").write_text("PDF", encoding="utf-8")

        bootstrap = SessionBootstrap(vault_root=self.vault_root)
        res = bootstrap.run()

        self.assertEqual(res["status"], "ATTENTION")
        self.assertEqual(res["inbox_count"], 2)
        self.assertIn("Notatka1.md", res["inbox_items"])
        self.assertIn("Artykul.pdf", res["inbox_items"])
        self.assertIsNone(res["ticket"])

    def test_bootstrap_broken_circuit_breaker(self) -> None:
        """Stan BROKEN: brak kanonicznego pliku zarządczego wyzwala bilet dla Maksa (Circuit Breaker)."""
        # Usuń wymagany plik zarządczy
        (self.vault_root / "04 Operacje" / "_Spis Operacji.md").unlink()

        bootstrap = SessionBootstrap(vault_root=self.vault_root)
        res = bootstrap.run()

        self.assertEqual(res["status"], "BROKEN")
        self.assertEqual(res["quality_status"], "BROKEN")
        self.assertIsNotNone(res["ticket"])
        t = res["ticket"]
        self.assertIn("component", t)
        self.assertIn("error", t)
        self.assertIn("recommended_action", t)
        self.assertIn("Maks", t["recommended_action"])

    def test_bootstrap_json_output_cli(self) -> None:
        """Weryfikacja flagi --json zwracającej prawidłowy format JSON."""
        script_path = _script_dir / "session_bootstrap.py"
        proc = subprocess.run(
            [sys.executable, str(script_path), "--vault-root", str(self.vault_root), "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertIn("status", data)
        self.assertIn("quality_status", data)
        self.assertIn("agenda_file", data)
        self.assertIn("inbox_count", data)
        self.assertIn("inbox_items", data)
        self.assertIn("projects_summary", data)
        self.assertIn("telemetry_statusline", data)
        self.assertIn("skills_eval_alert", data)
        self.assertEqual(data["skills_eval_alert"], [])
        self.assertIn("last_handoff", data)
        self.assertIsNone(data["last_handoff"])
        self.assertIn("ticket", data)

    def test_bootstrap_broken_exit_code_cli(self) -> None:
        """Stan BROKEN zwraca kod wyjścia 1 z CLI."""
        (self.vault_root / "03 Projekty" / "_Spis Projektów.md").unlink()
        script_path = _script_dir / "session_bootstrap.py"
        proc = subprocess.run(
            [sys.executable, str(script_path), "--vault-root", str(self.vault_root), "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "BROKEN")
        self.assertIsNotNone(data["ticket"])

    def _seed_master_db(self, rows: list) -> Path:
        db_path = self.vault_root / "07 Bazy Danych" / "lab_master.db"
        init_master_db(db_path)
        conn = get_master_db_connection(db_path)
        try:
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO subagent_dispatches
                    (dispatch_time, agent_name, task_type, tokens_used, status, summary_excerpt, note, skill_used, session_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    row,
                )
            conn.commit()
        finally:
            conn.close()
        return db_path

    def test_skills_eval_alert_triggers_when_n_ge_5(self) -> None:
        """Czujnik Gate 5 zwraca wpis dla skilla z N >= 5 (poza 'none') i komunikuje go w trybie tekstowym."""
        rows = []
        for idx in range(5):
            sid = f"sess-skill-{idx}"
            rows.append(("2026-12-01T10:00:00Z", "Maks", "code", 150, "accepted", "ok", None, "lab-python-architecture", sid))
            rows.append(("2026-12-01T10:05:00Z", "Ada", "audit", 50, "accepted", "Quality Gate: PASS", None, "none", sid))
        for idx in range(5):
            sid = f"sess-none-{idx}"
            verdict = "Quality Gate: PASS" if idx < 3 else "Quality Gate: FAIL"
            rows.append(("2026-12-01T11:00:00Z", "Maks", "code", 150, "accepted", "ok", None, "none", sid))
            rows.append(("2026-12-01T11:05:00Z", "Ada", "audit", 50, "accepted", verdict, None, "none", sid))
        for idx in range(2):
            sid = f"sess-small-{idx}"
            rows.append(("2026-12-01T12:00:00Z", "Maks", "code", 150, "accepted", "ok", None, "other-skill", sid))
            rows.append(("2026-12-01T12:05:00Z", "Ada", "audit", 50, "accepted", "Quality Gate: PASS", None, "none", sid))

        self._seed_master_db(rows)
        res = SessionBootstrap(vault_root=self.vault_root).run()

        self.assertEqual(res["status"], "READY")
        alerts = res["skills_eval_alert"]
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertEqual(alert["skill"], "lab-python-architecture")
        self.assertEqual(alert["total"], 5)
        self.assertEqual(alert["pass_rate"], 100.0)
        self.assertEqual(alert["none_pass_rate"], 60.0)
        self.assertEqual(alert["status"], "lepszy niż 'none' (kandydat do promocji)")

        text_out = format_text_output(res)
        self.assertIn("Ewaluacja skilli", text_out)
        self.assertIn("lab-python-architecture", text_out)

    def test_skills_eval_alert_empty_when_n_lt_5(self) -> None:
        """Skille z N < 5 oraz sama grupa 'none' nie generują alertu."""
        rows = []
        for idx in range(4):
            sid = f"sess-skill-{idx}"
            rows.append(("2026-12-01T10:00:00Z", "Maks", "code", 150, "accepted", "ok", None, "lab-python-architecture", sid))
            rows.append(("2026-12-01T10:05:00Z", "Ada", "audit", 50, "accepted", "Quality Gate: PASS", None, "none", sid))
        for idx in range(5):
            sid = f"sess-none-{idx}"
            rows.append(("2026-12-01T11:00:00Z", "Maks", "code", 150, "accepted", "ok", None, "none", sid))
            rows.append(("2026-12-01T11:05:00Z", "Ada", "audit", 50, "accepted", "Quality Gate: PASS", None, "none", sid))

        self._seed_master_db(rows)
        res = SessionBootstrap(vault_root=self.vault_root).run()

        self.assertEqual(res["status"], "READY")
        self.assertEqual(res["skills_eval_alert"], [])
        self.assertNotIn("Ewaluacja skilli", format_text_output(res))

    def test_skills_eval_alert_empty_when_no_db_or_no_session_id(self) -> None:
        """Brak bazy lub tabela bez kolumny session_id zwraca [] i nie psuje bootstrapu."""
        res_no_db = SessionBootstrap(vault_root=self.vault_root).run()
        self.assertEqual(res_no_db["status"], "READY")
        self.assertEqual(res_no_db["skills_eval_alert"], [])

        db_path = self.vault_root / "07 Bazy Danych" / "lab_master.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE subagent_dispatches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dispatch_time TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    tokens_used INTEGER,
                    status TEXT NOT NULL,
                    summary_excerpt TEXT,
                    note TEXT,
                    skill_used TEXT DEFAULT ''
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

        res_legacy = SessionBootstrap(vault_root=self.vault_root).run()
        self.assertEqual(res_legacy["status"], "READY")
        self.assertEqual(res_legacy["skills_eval_alert"], [])

    def test_last_handoff_reads_latest_session_log(self) -> None:
        """Pozytywny odczyt sekcji Handoff z najnowszego Dziennika Sesji."""
        logs_dir_old = self.vault_root / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "11"
        logs_dir_new = self.vault_root / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "12"
        logs_dir_old.mkdir(parents=True, exist_ok=True)
        logs_dir_new.mkdir(parents=True, exist_ok=True)

        (logs_dir_old / "2026-11-30-18-00_adam_stara.md").write_text(
            "# Dziennik\n\n## 4. Punkt Startowy Kolejnej Sesji (Handoff)\nStary handoff\n",
            encoding="utf-8",
        )
        (logs_dir_new / "2026-12-05-14-40_adam_sesja-3.md").write_text(
            "# Dziennik\n\n## 3. Kluczowe Decyzje\nOK\n\n"
            "## 4. Punkt Startowy Kolejnej Sesji (Handoff)\nDrenaż 1 elementu i testy PR-021.\n",
            encoding="utf-8",
        )

        res = SessionBootstrap(vault_root=self.vault_root).run()
        self.assertEqual(
            res["last_handoff"],
            {
                "file": "08 Zespół AI/Dzienniki Sesji/2026/12/2026-12-05-14-40_adam_sesja-3.md",
                "content": "Drenaż 1 elementu i testy PR-021.",
            },
        )

    def test_last_handoff_respects_custom_config_room_path(self) -> None:
        """Ścieżka do Dzienników Sesji jest pobierana z ConfigManager, nie na sztywno."""
        custom_ai_dir = self.vault_root / "99 AI Custom"
        (self.vault_root / "08 Zespół AI").rename(custom_ai_dir)
        cfg_path = self.vault_root / "lab.config.toml"
        cfg_text = cfg_path.read_text(encoding="utf-8").replace(
            'path = "08 Zespół AI"', 'path = "99 AI Custom"'
        )
        cfg_path.write_text(cfg_text, encoding="utf-8")

        logs_dir = custom_ai_dir / "Dzienniki Sesji" / "2026" / "12"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "2026-12-05-16-00_adam_custom.md").write_text(
            "## 4. Punkt Startowy Kolejnej Sesji (Handoff)\nKontynuacja w custom pokoju.\n",
            encoding="utf-8",
        )

        handoff = SessionBootstrap(vault_root=self.vault_root).read_last_handoff()
        self.assertEqual(
            handoff,
            {
                "file": "99 AI Custom/Dzienniki Sesji/2026/12/2026-12-05-16-00_adam_custom.md",
                "content": "Kontynuacja w custom pokoju.",
            },
        )

    def test_last_handoff_missing_dir_or_empty(self) -> None:
        """Brak katalogu Dzienniki Sesji lub brak plików zwraca None."""
        bootstrap = SessionBootstrap(vault_root=self.vault_root)
        self.assertIsNone(bootstrap.read_last_handoff())

        empty_dir = self.vault_root / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "12"
        empty_dir.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(bootstrap.read_last_handoff())

    def test_last_handoff_missing_section_returns_none(self) -> None:
        """Dziennik bez sekcji Handoff zwraca None."""
        logs_dir = self.vault_root / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "12"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "2026-12-05-14-40_adam_bez-handoff.md").write_text(
            "# Dziennik\n\n## 1. Cel\nBrak sekcji 4.\n",
            encoding="utf-8",
        )

        self.assertIsNone(SessionBootstrap(vault_root=self.vault_root).read_last_handoff())

    def test_last_handoff_io_error_returns_none(self) -> None:
        """Błąd I/O podczas odczytu dziennika zwraca bezpiecznie None."""
        from unittest.mock import patch

        logs_dir = self.vault_root / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "12"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = logs_dir / "2026-12-05-14-40_adam_ioerr.md"
        log_file.write_text("## 4. Punkt Startowy Kolejnej Sesji (Handoff)\nTest\n", encoding="utf-8")

        bootstrap = SessionBootstrap(vault_root=self.vault_root)
        with patch.object(Path, "read_text", side_effect=OSError("I/O error")):
            self.assertIsNone(bootstrap.read_last_handoff())


if __name__ == "__main__":
    unittest.main()
