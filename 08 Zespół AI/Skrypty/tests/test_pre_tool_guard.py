"""Testy jednostkowe Poziomu 1 Ochrony (PreToolUse Hook Guard) w Antigravity.

Weryfikuje:
  1. Fast-Path subagentów (<2 ms, paszport natychmiastowy bez blokad).
  2. Ścisłą białą listę odczytu dla Koordynatora (Zero Code Reading in Main) oraz licznik odczytów w czasie rzeczywistym (max 2).
  3. Białą listę zapisu Koordynatora (Agenda, Dashboard, brain/tmp) oraz twardą blokadę zapisu
     plików produkcyjnych (kod, projekty, baza wiedzy).
  4. Blokadę narzędzi zwiadu powłokowego (cat, grep, find, awk) oraz chainingu (&&, |).
  5. Klauzulę Fail-Safe (odporność na błędy wejścia, brak deadlocka).
  6. Poprawność pliku konfiguracyjnego .agents/hooks.json.

Standard: 100% Python Standard Library (Zero-Pip).
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab_core.pre_tool_guard import (
    ALLOWED_MANAGEMENT_FILES,
    COORDINATOR_READ_LIMIT,
    DENY_REASON_COMMAND,
    DENY_REASON_RECON,
    DENY_REASON_RESEARCH_MODEL,
    DENY_REASON_SUBAGENT_MISSING_MODEL,
    DENY_REASON_WRITE,
    DENY_REASON_READ_CODE,
    DENY_REASON_READ_LIMIT,
    DENY_REASON_READ_WHITELIST,
    evaluate_pre_tool,
    is_allowed_coordinator_command,
    is_allowed_coordinator_read,
    is_allowed_coordinator_subagent,
    is_allowed_coordinator_write,
    is_in_projects_or_operations,
    is_sensitive_path_access,
    is_subagent_session,
    main,
    normalize_target_path,
    reset_coordinator_read_counter,
)


class TestSubagentFastPath(unittest.TestCase):
    """Testy szybkiej ścieżki (Fast-Path) dla wyizolowanych subagentów."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lab_subagent_test_"))
        self.logs_dir = self.temp_dir / ".system_generated" / "logs"
        self.messages_dir = self.temp_dir / ".system_generated" / "messages"
        self.logs_dir.mkdir(parents=True)
        self.messages_dir.mkdir(parents=True)
        self.transcript = self.logs_dir / "transcript.jsonl"

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_subagent_detected_by_transcript_first_line(self) -> None:
        line0 = {
            "step_index": 0,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "<SYSTEM_MESSAGE>\n[Message] timestamp=2026-11-12T17:11:22Z sender=parent-1234 content=Zadanie\n</SYSTEM_MESSAGE>",
        }
        self.transcript.write_text(json.dumps(line0) + "\n", encoding="utf-8")

        t0 = time.perf_counter()
        is_sub = is_subagent_session(str(self.transcript))
        duration_ms = (time.perf_counter() - t0) * 1000

        self.assertTrue(is_sub)
        self.assertLess(duration_ms, 20.0)  # Zwykle < 1 ms

    def test_subagent_detected_by_incoming_messages_dir(self) -> None:
        # Pusty transkrypt, ale obecna wiadomość przychodząca w katalogu messages
        self.transcript.write_text("", encoding="utf-8")
        msg_file = self.messages_dir / "msg_001.json"
        msg_file.write_text(json.dumps({"sender": "parent-uuid", "content": "hello"}), encoding="utf-8")

        self.assertTrue(is_subagent_session(str(self.transcript)))

    def test_coordinator_with_incoming_messages_json_is_not_subagent(self) -> None:
        """Sesja główna (USER_EXPLICIT w kroku 0) z odpowiedziami subagentów w messages/ nie jest subagentem."""
        line0 = {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Witaj"}
        self.transcript.write_text(json.dumps(line0) + "\n", encoding="utf-8")
        msg_file = self.messages_dir / "reply_subagent.json"
        msg_file.write_text(json.dumps({"sender": "sub-123", "content": "destylat"}), encoding="utf-8")

        self.assertFalse(is_subagent_session(str(self.transcript)))
        res = evaluate_pre_tool({
            "toolCall": {"name": "write_file", "args": {"Path": "08 Zespół AI/Skrypty/lab_core/test.py"}},
            "transcriptPath": str(self.transcript),
        })
        self.assertEqual(res.get("decision"), "deny")

    def test_subagent_always_allowed_even_for_guarded_tools(self) -> None:
        line0 = {
            "step_index": 0,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "[Message] timestamp=2026-11-12 sender=parent-1234 content=test",
        }
        self.transcript.write_text(json.dumps(line0) + "\n", encoding="utf-8")

        # Subagent może swobodnie modyfikować kod i przeszukiwać repozytorium
        payloads = [
            {
                "toolCall": {"name": "run_command", "args": {"CommandLine": "grep -r 'todo' ."}},
                "transcriptPath": str(self.transcript),
            },
            {
                "toolCall": {"name": "read_file", "args": {"Path": "05 Baza Wiedzy/Architektura.md"}},
                "transcriptPath": str(self.transcript),
            },
            {
                "toolCall": {"name": "write_file", "args": {"Path": "08 Zespół AI/Skrypty/lab_core/test.py"}},
                "transcriptPath": str(self.transcript),
            },
        ]
        for p in payloads:
            res = evaluate_pre_tool(p)
            self.assertEqual(res.get("decision"), "allow", f"Failed for payload: {p}")


class TestCoordinatorReadGuard(unittest.TestCase):
    """Testy uprawnień odczytu (read_file / view_file) oraz białej listy ścieżek dla sesji Koordynatora."""

    def setUp(self) -> None:
        self.temp_vault = Path(tempfile.mkdtemp(prefix="lab_vault_test_"))
        self.state_file = self.temp_vault / "read_state.json"
        (self.temp_vault / "02 Warsztat").mkdir(parents=True)
        (self.temp_vault / "03 Projekty").mkdir(parents=True)
        (self.temp_vault / "04 Operacje").mkdir(parents=True)
        (self.temp_vault / "05 Baza Wiedzy").mkdir(parents=True)
        (self.temp_vault / "08 Zespół AI" / "Role" / "Koordynator").mkdir(parents=True)
        (self.temp_vault / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "11").mkdir(parents=True)
        (self.temp_vault / "08 Zespół AI" / "Skrypty" / "tests").mkdir(parents=True)

        (self.temp_vault / "AGENTS.md").write_text("# AGENTS", encoding="utf-8")
        (self.temp_vault / "GEMINI.md").write_text("# GEMINI", encoding="utf-8")
        (self.temp_vault / "lab.config.toml").write_text("[vault]", encoding="utf-8")
        (self.temp_vault / "02 Warsztat" / "2026-11-12 – Agenda Robocza.md").write_text("# Agenda", encoding="utf-8")
        (self.temp_vault / "02 Warsztat" / "Dashboard LAB.md").write_text("# Dashboard", encoding="utf-8")
        (self.temp_vault / "02 Warsztat" / "Notatka robocza.md").write_text("# Notatka", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "progress-report.md").parent.mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "03 Projekty" / "PR-021" / "progress-report.md").write_text("# Report", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "PR-021 Testowy.md").write_text("# Karta PR", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "README.md").write_text("# Readme", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "progress-report.md").parent.mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "04 Operacje" / "OP-009" / "progress-report.md").write_text("# Report", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "OP-009 Operacja.md").write_text("# Karta OP", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "README.md").write_text("# Readme", encoding="utf-8")
        (self.temp_vault / "08 Zespół AI" / "Dzienniki Sesji" / "2026" / "11" / "session.md").write_text("# Dziennik", encoding="utf-8")
        (self.temp_vault / "08 Zespół AI" / "Skrypty" / "session_bootstrap.py").write_text("# Code", encoding="utf-8")
        (self.temp_vault / "08 Zespół AI" / "Skrypty" / "tests" / "test_dummy.py").write_text("# Test", encoding="utf-8")

        # Koordynator: krok 0 to USER_EXPLICIT
        self.coord_transcript = self.temp_vault / "transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Witaj Adamie"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_vault, ignore_errors=True)

    def test_allowed_whitelist_reads_for_coordinator(self) -> None:
        """Koordynator może czytać wyłącznie pliki Agendy, Dzienników Sesji, Warsztatu oraz sesji."""
        allowed_paths = [
            "02 Warsztat/2026-11-12 – Agenda Robocza.md",
            "02 Warsztat/Dashboard LAB.md",
            "02 Warsztat/Notatka robocza.md",
            "08 Zespół AI/Dzienniki Sesji/2026/11/session.md",
            "/tmp/temp_debug.txt",
            str(Path.home() / ".gemini" / "antigravity" / "brain" / "session-123" / "transcript.jsonl"),
        ]
        for path_str in allowed_paths:
            # Reset stanu licznika przed każdym sprawdzeniem ścieżki
            reset_coordinator_read_counter(state_file=self.state_file)
            for tool_name in ("read_file", "view_file"):
                payload = {
                    "toolCall": {"name": tool_name, "args": {"Path": path_str}},
                    "transcriptPath": str(self.coord_transcript),
                }
                res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
                self.assertEqual(res.get("decision"), "allow", f"Powinien zezwolić na odczyt {path_str}")

    def test_zero_code_reading_in_main_session(self) -> None:
        """Koordynator ma bezwzględny zakaz czytania plików kodu .py i testów w sesji głównej."""
        code_paths = [
            "08 Zespół AI/Skrypty/session_bootstrap.py",
            "08 Zespół AI/Skrypty/checkpoint.py",
            "08 Zespół AI/Skrypty/tests/test_dummy.py",
            "08 Zespół AI/Skrypty/tests/anything.txt",
        ]
        for path_str in code_paths:
            reset_coordinator_read_counter(state_file=self.state_file)
            for tool_name in ("read_file", "view_file"):
                payload = {
                    "toolCall": {"name": tool_name, "args": {"Path": path_str}},
                    "transcriptPath": str(self.coord_transcript),
                }
                res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
                self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować inspekcję kodu {path_str}")
                self.assertIn("Koordynator nie ma uprawnień do inspekcji kodu w sesji głównej", res.get("reason", ""))

    def test_disallowed_non_whitelist_files(self) -> None:
        """Koordynator ma zakaz czytania bazy wiedzy, projektów, operacji, zasobów i konfiguracji w sesji głównej."""
        disallowed = [
            "AGENTS.md",
            "lab.config.toml",
            "05 Baza Wiedzy/Architektura.md",
            "03 Projekty/PR-017 LAB 3.0/Produkt/file.md",
            "07 Bazy Danych/lab_master.db",
        ]
        for path_str in disallowed:
            reset_coordinator_read_counter(state_file=self.state_file)
            payload = {
                "toolCall": {"name": "read_file", "args": {"Path": path_str}},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
            self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować odczyt spoza białej listy: {path_str}")
            self.assertIn("Koordynator może czytać wyłącznie pliki Agendy Roboczej", res.get("reason", ""))

    def test_allowed_management_files_in_projects_and_operations(self) -> None:
        """Koordynator może czytać karty (PR-*.md, OP-*.md) oraz progress-report.md i README.md w 03 Projekty oraz 04 Operacje."""
        (self.temp_vault / "03 Projekty" / "PR-021" / "pr-021-lowercase.md").write_text("# Karta lower", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "op-009.md").write_text("# Karta op lower", encoding="utf-8")
        management_paths = [
            "03 Projekty/PR-021/progress-report.md",
            "03 Projekty/PR-021/PR-021 Testowy.md",
            "03 Projekty/PR-021/README.md",
            "04 Operacje/OP-009/progress-report.md",
            "04 Operacje/OP-009/OP-009 Operacja.md",
            "04 Operacje/OP-009/README.md",
            # Wielkość liter (case-insensitivity)
            "03 Projekty/PR-021/pr-021-lowercase.md",
            "04 Operacje/OP-009/op-009.md",
            "03 Projekty/PR-021/readme.md",
        ]
        for path_str in management_paths:
            reset_coordinator_read_counter(state_file=self.state_file)
            for tool_name in ("read_file", "view_file"):
                payload = {
                    "toolCall": {"name": tool_name, "args": {"Path": path_str}},
                    "transcriptPath": str(self.coord_transcript),
                }
                res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
                self.assertEqual(res.get("decision"), "allow", f"Powinien zezwolić na odczyt pliku zarządczego: {path_str}")

    def test_disallowed_legacy_and_non_card_files_in_projects_and_operations(self) -> None:
        """Usunięte PLAN.md/STATUS.md oraz inne pliki niepasujące do wzorca PR-*.md/OP-*.md w 03/04 są blokowane."""
        (self.temp_vault / "03 Projekty" / "PR-021" / "PLAN.md").write_text("# Plan", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "STATUS.md").write_text("# Status", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "notatka-robocza.md").write_text("# Robocza", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "PR-abc.md").write_text("# Brak cyfr", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "PR-021.py").write_text("# Kod", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "PLAN.md").write_text("# Plan", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "STATUS.md").write_text("# Status", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009" / "OP-xyz.txt").write_text("txt", encoding="utf-8")

        disallowed_paths = [
            "03 Projekty/PR-021/PLAN.md",
            "03 Projekty/PR-021/STATUS.md",
            "03 Projekty/PR-021/plan.md",
            "03 Projekty/PR-021/status.md",
            "03 Projekty/PR-021/notatka-robocza.md",
            "03 Projekty/PR-021/PR-abc.md",
            "03 Projekty/PR-021/PR-021.py",
            "04 Operacje/OP-009/PLAN.md",
            "04 Operacje/OP-009/STATUS.md",
            "04 Operacje/OP-009/OP-xyz.txt",
        ]
        for path_str in disallowed_paths:
            reset_coordinator_read_counter(state_file=self.state_file)
            payload = {
                "toolCall": {"name": "read_file", "args": {"Path": path_str}},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
            self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować niedozwolony plik w 03/04: {path_str}")

    def test_disallowed_management_files_outside_projects_and_operations(self) -> None:
        """Pliki o nazwach zarządczych i kart (np. README.md, PR-021.md) poza 03 Projekty i 04 Operacje są nadal blokowane."""
        (self.temp_vault / "05 Baza Wiedzy" / "README.md").write_text("# Readme", encoding="utf-8")
        (self.temp_vault / "05 Baza Wiedzy" / "PR-021 Karta.md").write_text("# Karta", encoding="utf-8")
        (self.temp_vault / "05 Baza Wiedzy" / "progress-report.md").write_text("# Report", encoding="utf-8")
        (self.temp_vault / "05 Baza Wiedzy" / "Projekty").mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "05 Baza Wiedzy" / "Projekty" / "README.md").write_text("# Readme sub", encoding="utf-8")
        (self.temp_vault / "README.md").write_text("# Root Readme", encoding="utf-8")

        outside_paths = [
            "05 Baza Wiedzy/README.md",
            "05 Baza Wiedzy/PR-021 Karta.md",
            "05 Baza Wiedzy/progress-report.md",
            "05 Baza Wiedzy/Projekty/README.md",
            "README.md",
            "/opt/external_workspace/03 Projekty/PR-001/README.md",
            "03 Projekty/PR-021/../../05 Baza Wiedzy/PR-021 Karta.md",
        ]
        for path_str in outside_paths:
            reset_coordinator_read_counter(state_file=self.state_file)
            payload = {
                "toolCall": {"name": "read_file", "args": {"Path": path_str}},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault, state_file=self.state_file)
            self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować odczyt poza projektami/operacjami: {path_str}")
            self.assertIn("Koordynator może czytać wyłącznie pliki Agendy Roboczej", res.get("reason", ""))


class TestCoordinatorReadCounterGuard(unittest.TestCase):
    """Testy licznika odczytów w czasie rzeczywistym (max 2 odczyty przed delegacją)."""

    def setUp(self) -> None:
        self.temp_vault = Path(tempfile.mkdtemp(prefix="lab_vault_counter_test_"))
        self.state_file = self.temp_vault / "read_state.json"
        (self.temp_vault / "02 Warsztat").mkdir(parents=True)
        (self.temp_vault / "02 Warsztat" / "2026-11-18 – Agenda Robocza.md").write_text("# Agenda", encoding="utf-8")
        (self.temp_vault / "02 Warsztat" / "Dashboard LAB.md").write_text("# Dashboard", encoding="utf-8")
        (self.temp_vault / "02 Warsztat" / "Notatka robocza.md").write_text("# Notatka", encoding="utf-8")

        self.coord_transcript = self.temp_vault / "transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Witaj"}) + "\n",
            encoding="utf-8",
        )
        reset_coordinator_read_counter(state_file=self.state_file)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_vault, ignore_errors=True)

    def test_read_limit_blocks_third_consecutive_read(self) -> None:
        """Limit 2 kolejnych odczytów: 1. i 2. dozwolone, 3. próba zablokowana."""
        p1 = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/2026-11-18 – Agenda Robocza.md"}},
            "transcriptPath": str(self.coord_transcript),
        }
        p2 = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/Dashboard LAB.md"}},
            "transcriptPath": str(self.coord_transcript),
        }
        p3 = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/Notatka robocza.md"}},
            "transcriptPath": str(self.coord_transcript),
        }

        # Odczyt 1 -> OK
        res1 = evaluate_pre_tool(p1, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res1.get("decision"), "allow")

        # Odczyt 2 -> OK
        res2 = evaluate_pre_tool(p2, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res2.get("decision"), "allow")

        # Odczyt 3 -> BLOKADA REGUŁY 8
        res3 = evaluate_pre_tool(p3, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res3.get("decision"), "deny")
        self.assertIn("Wykorzystano limit 2 odczytów w sesji głównej", res3.get("reason", ""))
        self.assertIn("Zastosuj zasadę Stop & Ask", res3.get("reason", ""))

    def test_invoke_subagent_resets_read_counter(self) -> None:
        """Wywołanie invoke_subagent resetuje licznik odczytów."""
        p_read = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/2026-11-18 – Agenda Robocza.md"}},
            "transcriptPath": str(self.coord_transcript),
        }
        p_invoke = {
            "toolCall": {
                "name": "invoke_subagent",
                "args": {"TypeName": "research", "Model": "flash", "Role": "Badacz", "Prompt": "Zbadaj X"},
            },
            "transcriptPath": str(self.coord_transcript),
        }

        # 2 odczyty
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")

        # 3. odczyt zablokowany
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "deny")

        # Koordynator deleguje zadanie do subagenta
        self.assertEqual(evaluate_pre_tool(p_invoke, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")

        # Licznik zresetowany -> kolejny odczyt ponownie dozwolony
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")

    def test_switching_transcript_resets_counter_and_last_user_idx(self) -> None:
        """Przełączenie transcript_path na nową sesję resetuje licznik i last_user_step_idx."""
        # Sesja 1: długi transkrypt z wejściem użytkownika na kroku 10
        tr1 = self.temp_vault / "transcript_session1.jsonl"
        lines1 = [
            json.dumps({"step_index": i, "source": "SYSTEM", "content": f"msg {i}"})
            for i in range(10)
        ]
        lines1.append(json.dumps({"step_index": 10, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Sesja 1"}))
        tr1.write_text("\n".join(lines1) + "\n", encoding="utf-8")

        p_read_s1 = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/2026-11-18 – Agenda Robocza.md"}},
            "transcriptPath": str(tr1),
        }

        # Wykorzystaj 2 odczyty w Sesji 1
        self.assertEqual(evaluate_pre_tool(p_read_s1, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")
        self.assertEqual(evaluate_pre_tool(p_read_s1, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")
        # Trzeci zablokowany
        self.assertEqual(evaluate_pre_tool(p_read_s1, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "deny")

        # Sesja 2: nowa sesja z wejściem użytkownika na kroku 0 (indeks mniejszy niż 10 z poprzedniej sesji)
        tr2 = self.temp_vault / "transcript_session2.jsonl"
        tr2.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Sesja 2"}) + "\n",
            encoding="utf-8",
        )

        p_read_s2 = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/2026-11-18 – Agenda Robocza.md"}},
            "transcriptPath": str(tr2),
        }

        # W nowej sesji licznik musi być zresetowany do 0 i zezwolić na odczyt
        res = evaluate_pre_tool(p_read_s2, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res.get("decision"), "allow", "Nowa sesja powinna zresetować licznik pomimo niższego indeksu kroku")

    def test_new_user_message_in_transcript_resets_read_counter(self) -> None:
        """Nowy krok USER_EXPLICIT w bieżącym transkrypcie resetuje licznik odczytów."""
        tr = self.temp_vault / "transcript_turns.jsonl"
        tr.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Tura 1"}) + "\n",
            encoding="utf-8",
        )

        p_read = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/2026-11-18 – Agenda Robocza.md"}},
            "transcriptPath": str(tr),
        }

        # 2 odczyty w turze 1 -> OK
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "allow")
        # 3. odczyt -> zablokowany
        self.assertEqual(evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file).get("decision"), "deny")

        # Użytkownik odpowiada na czacie (krok 1: MODEL, krok 2: USER_EXPLICIT)
        with open(tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 1, "source": "MODEL", "content": "Pytanie do człowieka"}) + "\n")
            f.write(json.dumps({"step_index": 2, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Odpowiedź człowieka"}) + "\n")

        # Nowa tura po odpowiedzi człowieka -> licznik zresetowany, odczyt dozwolony
        res = evaluate_pre_tool(p_read, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res.get("decision"), "allow", "Nowy krok użytkownika powinien zresetować licznik odczytów")

    def test_read_limit_consumed_by_project_management_files(self) -> None:
        """Odczyty plików zarządczych z 03 Projekty oraz 04 Operacje zużywają limit 2 odczytów."""
        (self.temp_vault / "03 Projekty" / "PR-021").mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "03 Projekty" / "PR-021" / "progress-report.md").write_text("# Report", encoding="utf-8")
        (self.temp_vault / "03 Projekty" / "PR-021" / "PR-021 Test.md").write_text("# Karta PR", encoding="utf-8")
        (self.temp_vault / "04 Operacje" / "OP-009").mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "04 Operacje" / "OP-009" / "OP-009 Operacja.md").write_text("# Karta OP", encoding="utf-8")

        p1 = {
            "toolCall": {"name": "read_file", "args": {"Path": "03 Projekty/PR-021/progress-report.md"}},
            "transcriptPath": str(self.coord_transcript),
        }
        p2 = {
            "toolCall": {"name": "read_file", "args": {"Path": "03 Projekty/PR-021/PR-021 Test.md"}},
            "transcriptPath": str(self.coord_transcript),
        }
        p3 = {
            "toolCall": {"name": "read_file", "args": {"Path": "04 Operacje/OP-009/OP-009 Operacja.md"}},
            "transcriptPath": str(self.coord_transcript),
        }

        # Odczyt 1 -> OK
        res1 = evaluate_pre_tool(p1, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res1.get("decision"), "allow")

        # Odczyt 2 -> OK
        res2 = evaluate_pre_tool(p2, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res2.get("decision"), "allow")

        # Odczyt 3 -> BLOKADA REGUŁY 8
        res3 = evaluate_pre_tool(p3, vault_root=self.temp_vault, state_file=self.state_file)
        self.assertEqual(res3.get("decision"), "deny")
        self.assertIn("Wykorzystano limit 2 odczytów w sesji głównej", res3.get("reason", ""))


class TestCoordinatorWriteGuard(unittest.TestCase):
    """Testy uprawnień zapisu (write_file / edit_file) dla sesji Koordynatora."""

    def setUp(self) -> None:
        self.temp_vault = Path(tempfile.mkdtemp(prefix="lab_vault_write_test_"))
        (self.temp_vault / "02 Warsztat").mkdir(parents=True)
        self.coord_transcript = self.temp_vault / "transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Witaj"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_vault, ignore_errors=True)

    def test_allowed_writes(self) -> None:
        allowed = [
            "02 Warsztat/2026-11-12 – Agenda Robocza.md",
            "/tmp/temp_output.json",
            str(Path.home() / ".gemini" / "antigravity" / "brain" / "session" / "artifact.md"),
        ]
        for path_str in allowed:
            self.assertTrue(
                is_allowed_coordinator_write(path_str, self.temp_vault),
                f"Should allow write: {path_str}",
            )
            for tool_name in ("write_file", "edit_file"):
                payload = {
                    "toolCall": {"name": tool_name, "args": {"Path": path_str, "Content": "x"}},
                    "transcriptPath": str(self.coord_transcript),
                }
                res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
                self.assertEqual(res.get("decision"), "allow", f"Failed for {tool_name} on {path_str}")

    def test_denied_writes(self) -> None:
        denied = [
            "AGENTS.md",
            "lab.config.toml",
            "02 Warsztat/Dashboard LAB.md",
            "08 Zespół AI/Skrypty/test.py",
            "05 Baza Wiedzy/nowa.md",
            "03 Projekty/PR-017/nowy.md",
        ]
        for path_str in denied:
            self.assertFalse(
                is_allowed_coordinator_write(path_str, self.temp_vault),
                f"Should deny write: {path_str}",
            )
            for tool_name in ("write_file", "edit_file"):
                payload = {
                    "toolCall": {"name": tool_name, "args": {"Path": path_str, "Content": "x"}},
                    "transcriptPath": str(self.coord_transcript),
                }
                res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
                self.assertEqual(res.get("decision"), "deny", f"Should deny {tool_name} on {path_str}")
                self.assertEqual(res.get("reason"), DENY_REASON_WRITE)


class TestCoordinatorCommandGuard(unittest.TestCase):
    """Testy poleceń powłoki (run_command) dla sesji Koordynatora."""

    def test_allowed_commands(self) -> None:
        allowed = [
            'python3 "08 Zespół AI/Skrypty/session_bootstrap.py" --json',
            'python3 "08 Zespół AI/Skrypty/checkpoint.py"',
            'python3 "08 Zespół AI/Skrypty/check_quality.py" --summary',
            'python3 "08 Zespół AI/Skrypty/rollover_agenda.py"',
            'python3 "08 Zespół AI/Skrypty/lab_core/subagents.py" --file x.md',
            'PYTHONPATH="08 Zespół AI/Skrypty" python3 -m lab_core.subagents --file x.md',
            'python3 "08 Zespół AI/Skrypty/lab_core/telemetry.py"',
            'PYTHONPATH="08 Zespół AI/Skrypty" python3 -W ignore::RuntimeWarning:runpy -m lab_core.telemetry --statusline',
            'sqlite3 "07 Bazy Danych/lab_master.db" "SELECT count(*) FROM subagent_dispatches;"',
            "git status",
            "git branch",
            "git diff",
            "date",
            "pwd",
        ]
        for cmd in allowed:
            ok, reason = is_allowed_coordinator_command(cmd)
            self.assertTrue(ok, f"Command should be allowed: {cmd} (reason: {reason})")

    def test_denied_recon_commands(self) -> None:
        recon = [
            "cat AGENTS.md",
            'grep "TODO" "02 Warsztat/Agenda.md"',
            'rg "pattern" .',
            'find "05 Baza Wiedzy" -name "*.md"',
            "awk '{print $1}' file.txt",
            "head -n 20 file.txt",
            "tail -f log.txt",
            # Chaining z narzędziem zwiadu
            'python3 "08 Zespół AI/Skrypty/session_bootstrap.py" && grep "error" log.txt',
            "git status | cat",
            "xargs cat file.txt",
        ]
        for cmd in recon:
            ok, reason = is_allowed_coordinator_command(cmd)
            self.assertFalse(ok, f"Recon command should be denied: {cmd}")
            self.assertEqual(reason, DENY_REASON_RECON, f"Wrong reason for {cmd}: {reason}")

    def test_denied_modifying_or_unauthorized_commands(self) -> None:
        denied = [
            'python3 -m unittest discover "08 Zespół AI/Skrypty/tests"',
            'python3 -c "import os; os.system(\'ls\')"',
            'rm -rf "03 Projekty"',
            "mv file1 file2",
            'git commit -m "hack"',
            'sqlite3 "other.db" "DROP TABLE users;"',
            # Subshell injection
            'python3 "08 Zespół AI/Skrypty/session_bootstrap.py" $(cat secret)',
            'python3 "08 Zespół AI/Skrypty/session_bootstrap.py" `cat secret`',
        ]
        for cmd in denied:
            ok, reason = is_allowed_coordinator_command(cmd)
            self.assertFalse(ok, f"Command should be denied: {cmd}")
            self.assertEqual(reason, DENY_REASON_COMMAND, f"Wrong reason for {cmd}: {reason}")


class TestFailSafeFallback(unittest.TestCase):
    """Testy odporności na awarie (Fail-Safe) - brak deadlocka skarbca."""

    def test_corrupted_json_input(self) -> None:
        old_stdin = sys.stdin
        old_stdout = sys.stdout
        try:
            sys.stdin = io.StringIO("To nie jest poprawny JSON {{{")
            sys.stdout = io.StringIO()
            main()
            out = sys.stdout.getvalue().strip()
            data = json.loads(out)
            self.assertEqual(data.get("decision"), "allow")
            self.assertIn("fail-safe fallback", data.get("reason", ""))
        finally:
            sys.stdin = old_stdin
            sys.stdout = old_stdout

    def test_empty_stdin(self) -> None:
        old_stdin = sys.stdin
        old_stdout = sys.stdout
        try:
            sys.stdin = io.StringIO("")
            sys.stdout = io.StringIO()
            main()
            out = sys.stdout.getvalue().strip()
            data = json.loads(out)
            self.assertEqual(data.get("decision"), "allow")
        finally:
            sys.stdin = old_stdin
            sys.stdout = old_stdout

    def test_missing_transcript_handled_safely(self) -> None:
        payload = {
            "toolCall": {"name": "read_file", "args": {"Path": "02 Warsztat/Dashboard LAB.md"}},
            "transcriptPath": "/nieistniejaca/sciezka/transcript.jsonl",
        }
        res = evaluate_pre_tool(payload)
        self.assertEqual(res.get("decision"), "allow")


class TestCoordinatorSubagentGuard(unittest.TestCase):
    """Testy weryfikacji wywołań invoke_subagent w sesji głównej Koordynatora."""

    def setUp(self) -> None:
        self.temp_vault = Path(tempfile.mkdtemp(prefix="lab_vault_subagent_test_"))
        self.coord_transcript = self.temp_vault / "transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Start"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_vault, ignore_errors=True)

    def test_missing_or_empty_model_is_denied(self) -> None:
        cases = [
            {},
            {"TypeName": "self"},
            {"TypeName": "research"},
            {"TypeName": "self", "Model": ""},
            {"TypeName": "self", "Model": "   "},
            {"type_name": "research", "model": None},
        ]
        for args in cases:
            ok, reason = is_allowed_coordinator_subagent(args)
            self.assertFalse(ok, f"Expected deny for args: {args}")
            self.assertEqual(reason, DENY_REASON_SUBAGENT_MISSING_MODEL)

            payload = {
                "toolCall": {"name": "invoke_subagent", "args": args},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
            self.assertEqual(res.get("decision"), "deny")
            self.assertEqual(res.get("reason"), DENY_REASON_SUBAGENT_MISSING_MODEL)

    def test_research_subagent_model_enforcement(self) -> None:
        # Zabronione dla research: inherit, pro oraz inne
        denied_models = ["inherit", "pro", "INHERIT", "PRO", "ultra"]
        for m in denied_models:
            args = {"TypeName": "research", "Model": m}
            ok, reason = is_allowed_coordinator_subagent(args)
            self.assertFalse(ok, f"Expected deny for research with model={m}")
            self.assertEqual(reason, DENY_REASON_RESEARCH_MODEL)

            payload = {
                "toolCall": {"name": "invoke_subagent", "args": args},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
            self.assertEqual(res.get("decision"), "deny")
            self.assertEqual(res.get("reason"), DENY_REASON_RESEARCH_MODEL)

        # Dozwolone dla research: flash, flash_lite (case-insensitive)
        allowed_models = ["flash", "flash_lite", "FLASH", "Flash_Lite", "  flash  "]
        for m in allowed_models:
            args = {"TypeName": "research", "Model": m}
            ok, reason = is_allowed_coordinator_subagent(args)
            self.assertTrue(ok, f"Expected allow for research with model={m}")
            self.assertIsNone(reason)

            payload = {
                "toolCall": {"name": "invoke_subagent", "args": args},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
            self.assertEqual(res.get("decision"), "allow")

    def test_self_subagent_model_enforcement(self) -> None:
        # Dozwolone dla self: flash, flash_lite, inherit, pro
        allowed_models = ["flash", "flash_lite", "inherit", "pro", "FLASH", "Inherit", "PRO"]
        for m in allowed_models:
            args = {"TypeName": "self", "Model": m}
            ok, reason = is_allowed_coordinator_subagent(args)
            self.assertTrue(ok, f"Expected allow for self with model={m}")
            self.assertIsNone(reason)

            payload = {
                "toolCall": {"name": "invoke_subagent", "args": args},
                "transcriptPath": str(self.coord_transcript),
            }
            res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
            self.assertEqual(res.get("decision"), "allow")

        # Niedozwolony model dla self (np. nieznany string)
        args_invalid = {"TypeName": "self", "Model": "invalid_model"}
        ok, reason = is_allowed_coordinator_subagent(args_invalid)
        self.assertFalse(ok)
        self.assertIn("Niedozwolona wartość", reason or "")

    def test_alternative_keys_supported(self) -> None:
        payload = {
            "tool_name": "invoke_subagent",
            "tool_input": {"type_name": "research", "model": "flash"},
            "transcript_path": str(self.coord_transcript),
        }
        res = evaluate_pre_tool(payload, vault_root=self.temp_vault)
        self.assertEqual(res.get("decision"), "allow")


class TestHooksJsonConfig(unittest.TestCase):
    """Weryfikacja konfiguracji .agents/hooks.json w korzeniu skarbca."""

    def test_hooks_json_exists_and_valid(self) -> None:
        vault_root = Path(__file__).resolve().parent.parent.parent.parent
        hooks_path = vault_root / ".agents" / "hooks.json"
        self.assertTrue(hooks_path.is_file(), f"Missing hooks.json at {hooks_path}")

        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("lab-governance-guard", data)
        guard = data["lab-governance-guard"]
        self.assertTrue(guard.get("enabled"))
        self.assertIn("PreToolUse", guard)

        ptu = guard["PreToolUse"]
        self.assertIsInstance(ptu, list)
        self.assertGreaterEqual(len(ptu), 1)

        rule = ptu[0]
        matcher = rule.get("matcher", "")
        for tool in ("run_command", "read_file", "write_file", "edit_file", "invoke_subagent"):
            self.assertIn(tool, matcher)

        hooks_list = rule.get("hooks", [])
        self.assertGreaterEqual(len(hooks_list), 1)
        cmd = hooks_list[0].get("command", "")
        self.assertIn("pre_tool_guard.py", cmd)
        self.assertIn("../08 Zespół AI", cmd)

    def test_codex_cli_pre_tool_use_adapter(self) -> None:
        from lab_core.pre_tool_guard import evaluate_pre_tool

        vault_root = Path(__file__).resolve().parents[3]
        # Codex CLI Bash z niedozwolonym poleceniem -> deny
        res_bad_cmd = evaluate_pre_tool({
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "grep -rn secret ."},
        }, vault_root=vault_root)
        self.assertEqual(res_bad_cmd["decision"], "deny")

        # Codex CLI shell z listą argumentów dla dozwolonego skryptu -> allow
        res_ok_cmd = evaluate_pre_tool({
            "hook_event_name": "PreToolUse",
            "tool_name": "shell",
            "tool_input": {"command": ["python3", "08 Zespół AI/Skrypty/checkpoint.py"]},
        }, vault_root=vault_root)
        self.assertEqual(res_ok_cmd["decision"], "allow")

        # Codex CLI apply_patch na plik produkcyjny -> deny
        res_bad_patch = evaluate_pre_tool({
            "hook_event_name": "PreToolUse",
            "tool_name": "apply_patch",
            "tool_input": {"input": "*** Begin Patch\n*** Update File: 08 Zespół AI/Skrypty/lab_core/setup.py\n*** End Patch"},
        }, vault_root=vault_root)
        self.assertEqual(res_bad_patch["decision"], "deny")

    def test_codex_serialized_json_and_exec_command_and_apply_patch(self) -> None:
        from lab_core.pre_tool_guard import evaluate_pre_tool

        vault_root = Path(__file__).resolve().parents[3]

        # 1. exec_command w SHELL_TOOLS ze zserializowanym JSON w arguments
        res_exec_ok = evaluate_pre_tool({
            "name": "exec_command",
            "arguments": json.dumps({"cmd": "git status"}),
        }, vault_root=vault_root)
        self.assertEqual(res_exec_ok["decision"], "allow")

        res_exec_deny = evaluate_pre_tool({
            "name": "exec_command",
            "arguments": json.dumps({"cmd": "grep -rn secret ."}),
        }, vault_root=vault_root)
        self.assertEqual(res_exec_deny["decision"], "deny")

        # 2. apply_patch w WRITE_TOOLS ze zserializowanym JSON w args na plik kodu -> deny
        res_patch_code = evaluate_pre_tool({
            "tool_name": "apply_patch",
            "args": json.dumps({
                "patch": "*** Update File: 08 Zespół AI/Skrypty/lab_core/pre_tool_guard.py\n@@ -1 +1 @@\n",
            }),
        }, vault_root=vault_root)
        self.assertEqual(res_patch_code["decision"], "deny")

        # 3. apply_patch na Agendę Roboczą w Warsztacie -> allow
        res_patch_agenda = evaluate_pre_tool({
            "tool_name": "apply_patch",
            "arguments": json.dumps({
                "patch": "*** Update File: 02 Warsztat/2026-11-19 – Agenda Robocza.md\n@@ -1 +1 @@\n",
            }),
        }, vault_root=vault_root)
        self.assertEqual(res_patch_agenda["decision"], "allow")


class TestSensitivePathGuard(unittest.TestCase):
    """Testy twardej blokady ścieżek wrażliwych (działa przed Fast-Path subagentów)."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lab_sensitive_guard_"))
        logs_dir = self.temp_dir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True)
        self.subagent_transcript = logs_dir / "transcript.jsonl"
        line0 = {
            "step_index": 0,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "[Message] timestamp=2026-12-05 sender=parent-1234 content=Zadanie",
        }
        self.subagent_transcript.write_text(json.dumps(line0) + "\n", encoding="utf-8")

        self.coord_transcript = self.temp_dir / "coord_transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Start"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_subagent_blocked_on_sensitive_file_reads_and_writes(self) -> None:
        sensitive_paths = [
            ".env",
            ".env.local",
            ".env.production",
            "08 Zespół AI/.env",
            "~/.ssh/id_rsa",
            "/Users/" + "tester/.ssh/config",
            "~/.aws/credentials",
            "/home/" + "tester/.aws/config",
            "~/.netrc",
            "/Users/" + "tester/.netrc",
            "~/.config/gh/hosts.yml",
            "/Users/" + "tester/.config/gh/config.yml",
            "~/.config/rclone/rclone.conf",
            "backup/rclone.conf",
            "certs/server.pem",
            "secrets/private.key",
        ]
        for path_str in sensitive_paths:
            for tool_name in ("read_file", "write_file", "edit_file"):
                res = evaluate_pre_tool({
                    "toolCall": {"name": tool_name, "args": {"Path": path_str}},
                    "transcriptPath": str(self.subagent_transcript),
                })
                self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować {tool_name} dla {path_str}")
                self.assertIn("wrażliw", res.get("reason", "").lower())

    def test_subagent_blocked_on_sensitive_shell_commands(self) -> None:
        sensitive_cmds = [
            "cat ~/.ssh/id_rsa",
            "head -n 20 .env",
            "grep SECRET .env.production",
            "cat ~/.aws/credentials",
            "cat ~/.netrc",
            "cat ~/.config/gh/hosts.yml",
            "cat ~/.config/rclone/rclone.conf",
            "cat rclone.conf",
            "openssl x509 -in certs/server.pem -text",
            "chmod 600 keys/deploy.key",
            "python3 -c \"print(open('.env').read())\"",
            "bash -c 'cat ~/.ssh/id_ed25519'",
        ]
        for cmd in sensitive_cmds:
            res = evaluate_pre_tool({
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                "transcriptPath": str(self.subagent_transcript),
            })
            self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować polecenie: {cmd}")
            self.assertIn("wrażliw", res.get("reason", "").lower())

    def test_coordinator_also_blocked_on_sensitive_paths(self) -> None:
        res_read = evaluate_pre_tool({
            "toolCall": {"name": "read_file", "args": {"Path": ".env"}},
            "transcriptPath": str(self.coord_transcript),
        })
        self.assertEqual(res_read.get("decision"), "deny")
        self.assertIn("wrażliw", res_read.get("reason", "").lower())

        res_cmd = evaluate_pre_tool({
            "toolCall": {"name": "run_command", "args": {"CommandLine": "cat ~/.ssh/id_rsa"}},
            "transcriptPath": str(self.coord_transcript),
        })
        self.assertEqual(res_cmd.get("decision"), "deny")
        self.assertIn("wrażliw", res_cmd.get("reason", "").lower())

    def test_no_false_positives_on_normal_files_and_commands(self) -> None:
        safe_paths = [
            "08 Zespół AI/Skrypty/lab_core/telemetry.py",
            "08 Zespół AI/Skrypty/monkey.py",
            ".env.example",
            "05 Baza Wiedzy/keyboard_shortcuts.md",
            "08 Zespół AI/Skrypty/key_manager.py",
            "08 Zespół AI/Skrypty/pem_parser.py",
        ]
        for path_str in safe_paths:
            res = evaluate_pre_tool({
                "toolCall": {"name": "read_file", "args": {"Path": path_str}},
                "transcriptPath": str(self.subagent_transcript),
            })
            self.assertEqual(res.get("decision"), "allow", f"Fałszywy alarm dla ścieżki: {path_str}")

        safe_cmds = [
            'python3 "08 Zespół AI/Skrypty/check_quality.py" --summary',
            "python3 -W ignore::RuntimeWarning:runpy -m lab_core.telemetry --statusline",
            "cat 08 Zespół AI/Skrypty/monkey.py",
            "ls -la 08 Zespół AI/Skrypty/lab_core",
        ]
        for cmd in safe_cmds:
            res = evaluate_pre_tool({
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                "transcriptPath": str(self.subagent_transcript),
            })
            self.assertEqual(res.get("decision"), "allow", f"Fałszywy alarm dla polecenia: {cmd}")

    def test_direct_is_sensitive_path_access_helper(self) -> None:
        blocked, reason = is_sensitive_path_access("read_file", {"Path": "~/.ssh/id_rsa"})
        self.assertTrue(blocked)
        self.assertIsNotNone(reason)

        safe, reason_ok = is_sensitive_path_access(
            "read_file", {"Path": "08 Zespół AI/Skrypty/lab_core/telemetry.py"}
        )
        self.assertFalse(safe)
        self.assertIsNone(reason_ok)


class TestCoordinatorKnowledgeReadOptionA(unittest.TestCase):
    """Testy Opcji A: konfigurowalny odczyt Read-Only pokoi wiedzy oraz limit linii i odczytów."""

    def setUp(self) -> None:
        self.temp_vault = Path(tempfile.mkdtemp(prefix="lab_opt_a_test_"))
        self.state_file = self.temp_vault / "read_state.json"
        self.coord_transcript = self.temp_vault / "coord_transcript.jsonl"
        self.coord_transcript.write_text(
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "content": "Start"}) + "\n",
            encoding="utf-8",
        )
        reset_coordinator_read_counter(state_file=self.state_file)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_vault, ignore_errors=True)

    def _write_config(
        self,
        *,
        enabled: bool,
        read_limit: int = 5,
        max_lines: int = 250,
        inbox_dir: str = "01 Skrzynka",
        kb_dir: str = "05 Baza Wiedzy",
        assets_dir: str = "06 Zasoby",
    ) -> None:
        for d in (
            inbox_dir,
            "02 Warsztat",
            "03 Projekty",
            "04 Operacje",
            kb_dir,
            assets_dir,
            "07 Bazy Danych",
            "08 Zespół AI",
        ):
            (self.temp_vault / d).mkdir(parents=True, exist_ok=True)

        toml_text = f"""
[system]
id = "lab-test"
instance_name = "LAB"
version = "3.0.0"
language = "pl"
timezone = "Europe/Warsaw"

[storage]
root_var = "VAULT_ROOT"
relative_mode = true
root_indicator = "lab.config.toml"

[coordinator_guard]
knowledge_readonly_enabled = {"true" if enabled else "false"}
coordinator_read_limit = {read_limit}
knowledge_read_max_lines = {max_lines}

[rooms.r01_inbox]
id = "r01_inbox"
code = "01"
role = "ingestion"
policy = "drain-to-zero"
name = "Skrzynka"
path = "{inbox_dir}"
color = "#bf616a"

[rooms.r02_workshop]
id = "r02_workshop"
code = "02"
role = "daily-workbench"
policy = "daily-journal-wip"
name = "Warsztat"
path = "02 Warsztat"
color = "#d19a66"

[rooms.r03_projects]
id = "r03_projects"
code = "03"
role = "active-projects"
policy = "bounded-initiatives"
name = "Projekty"
path = "03 Projekty"
color = "#61afef"

[rooms.r04_operations]
id = "r04_operations"
code = "04"
role = "lifecycle-routines"
policy = "continuous-responsibilities"
name = "Operacje"
path = "04 Operacje"
color = "#2982db"

[rooms.r05_knowledge]
id = "r05_knowledge"
code = "05"
role = "atomic-synthesis-and-research"
policy = "evergreen-and-research"
name = "Baza Wiedzy"
path = "{kb_dir}"
color = "#98c379"

[rooms.r06_assets]
id = "r06_assets"
code = "06"
role = "reference-and-assets"
policy = "reference-archive"
name = "Zasoby"
path = "{assets_dir}"
color = "#b48ead"

[rooms.r07_databases]
id = "r07_databases"
code = "07"
role = "sqlite-relational"
policy = "read-heavy-wal"
name = "Bazy Danych"
path = "07 Bazy Danych"
color = "#b57a86"

[rooms.r08_aiteam]
id = "r08_aiteam"
code = "08"
role = "governance-and-engine"
policy = "ai-orchestration"
name = "Zespół AI"
path = "08 Zespół AI"
color = "#c678dd"

[ai_team.coordinator]
role_key = "coordinator"
role = "Koordynator Zespołu AI"
assigned_name = "Adam"

[ai_team.governance_qa]
role_key = "auditor"
role = "Niezależny Główny Audytor i Jakość"
assigned_name = "Ada"

[presentation]
theme_preset = "github-light"
font_sans = "sans-serif"
font_mono = "monospace"
"""
        (self.temp_vault / "lab.config.toml").write_text(toml_text.strip() + "\n", encoding="utf-8")

    def test_knowledge_rooms_allowed_when_enabled_even_with_custom_room_paths(self) -> None:
        self._write_config(
            enabled=True,
            read_limit=5,
            max_lines=250,
            inbox_dir="Inbox_Custom",
            kb_dir="KB_Custom",
            assets_dir="Assets_Custom",
        )
        files = [
            "Inbox_Custom/notatka.md",
            "KB_Custom/MOC.md",
            "Assets_Custom/Notatki/artykul.md",
        ]
        for rel in files:
            (self.temp_vault / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.temp_vault / rel).write_text("linia 1\nlinia 2\n", encoding="utf-8")

        for rel in files:
            reset_coordinator_read_counter(state_file=self.state_file)
            res = evaluate_pre_tool(
                {
                    "toolCall": {"name": "read_file", "args": {"Path": rel}},
                    "transcriptPath": str(self.coord_transcript),
                },
                vault_root=self.temp_vault,
                state_file=self.state_file,
            )
            self.assertEqual(res.get("decision"), "allow", f"Powinien zezwolić na odczyt {rel}")

    def test_knowledge_rooms_blocked_when_disabled(self) -> None:
        self._write_config(enabled=False, read_limit=2, max_lines=250)
        files = [
            "01 Skrzynka/notatka.md",
            "05 Baza Wiedzy/MOC.md",
            "06 Zasoby/Notatki/artykul.md",
        ]
        for rel in files:
            (self.temp_vault / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.temp_vault / rel).write_text("linia 1\n", encoding="utf-8")

        for rel in files:
            reset_coordinator_read_counter(state_file=self.state_file)
            res = evaluate_pre_tool(
                {
                    "toolCall": {"name": "read_file", "args": {"Path": rel}},
                    "transcriptPath": str(self.coord_transcript),
                },
                vault_root=self.temp_vault,
                state_file=self.state_file,
            )
            self.assertEqual(res.get("decision"), "deny", f"Powinien zablokować {rel} przy fladze false")
            self.assertEqual(res.get("reason"), DENY_REASON_READ_WHITELIST)

    def test_knowledge_line_limit_enforced_and_allows_bounded_ranges(self) -> None:
        self._write_config(enabled=True, read_limit=5, max_lines=250)
        exact_file = self.temp_vault / "06 Zasoby" / "exact_250.md"
        exact_file.write_text("\n".join(f"L{i}" for i in range(1, 251)) + "\n", encoding="utf-8")

        large_file = self.temp_vault / "06 Zasoby" / "large_300.md"
        large_file.write_text("\n".join(f"L{i}" for i in range(1, 301)) + "\n", encoding="utf-8")

        # 250 linii bez StartLine/EndLine -> allow
        res_exact = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "06 Zasoby/exact_250.md"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_exact.get("decision"), "allow")

        # 300 linii bez zakresu -> deny z liczbą linii i instrukcją
        res_no_range = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "06 Zasoby/large_300.md"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_no_range.get("decision"), "deny")
        self.assertIn("300", res_no_range.get("reason", ""))
        self.assertIn("StartLine", res_no_range.get("reason", ""))
        self.assertIn("EndLine", res_no_range.get("reason", ""))

        # Tylko StartLine bez EndLine -> deny
        res_partial = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "06 Zasoby/large_300.md", "StartLine": 1}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_partial.get("decision"), "deny")

        # Zakres 251 linii (1..251) -> deny
        res_too_wide = evaluate_pre_tool(
            {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "06 Zasoby/large_300.md", "StartLine": 1, "EndLine": 251},
                },
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_too_wide.get("decision"), "deny")
        self.assertIn("300", res_too_wide.get("reason", ""))
        self.assertIn("250", res_too_wide.get("reason", ""))

        # Niepoprawny zakres (StartLine > EndLine) -> deny
        res_invalid_range = evaluate_pre_tool(
            {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "06 Zasoby/large_300.md", "StartLine": 50, "EndLine": 10},
                },
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_invalid_range.get("decision"), "deny")

        # Dokładnie 250 linii (1..250) -> allow
        res_ok_range = evaluate_pre_tool(
            {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "06 Zasoby/large_300.md", "StartLine": 1, "EndLine": 250},
                },
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_ok_range.get("decision"), "allow")

    def test_configurable_read_limit_of_5(self) -> None:
        self._write_config(enabled=True, read_limit=5, max_lines=250)
        kb_file = self.temp_vault / "05 Baza Wiedzy" / "atom.md"
        kb_file.write_text("# Atom\n", encoding="utf-8")

        for i in range(5):
            res = evaluate_pre_tool(
                {
                    "toolCall": {"name": "read_file", "args": {"Path": "05 Baza Wiedzy/atom.md"}},
                    "transcriptPath": str(self.coord_transcript),
                },
                vault_root=self.temp_vault,
                state_file=self.state_file,
            )
            self.assertEqual(res.get("decision"), "allow", f"Odczyt nr {i + 1} powinien przejść")

        res_6 = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "05 Baza Wiedzy/atom.md"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_6.get("decision"), "deny")
        self.assertIn("Wykorzystano limit 5 odczytów w sesji głównej", res_6.get("reason", ""))

    def test_no_regression_on_code_writes_and_prefix_traversal(self) -> None:
        self._write_config(enabled=True, read_limit=5, max_lines=250)
        (self.temp_vault / "06 Zasoby" / "helper.py").write_text("print(1)\n", encoding="utf-8")
        (self.temp_vault / "05 Baza Wiedzy" / "cache.db").write_text("", encoding="utf-8")
        (self.temp_vault / "05 Baza Wiedzy_backup").mkdir(parents=True, exist_ok=True)
        (self.temp_vault / "05 Baza Wiedzy_backup" / "sekret.md").write_text("x\n", encoding="utf-8")

        # Kod .py w pokoju wiedzy nadal zablokowany
        res_py = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "06 Zasoby/helper.py"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_py.get("decision"), "deny")
        self.assertEqual(res_py.get("reason"), DENY_REASON_READ_CODE)

        # Baza .db w pokoju wiedzy nadal zablokowana
        res_db = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "05 Baza Wiedzy/cache.db"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_db.get("decision"), "deny")

        # Zapis do pokoju wiedzy nadal zablokowany
        res_write = evaluate_pre_tool(
            {
                "toolCall": {"name": "write_file", "args": {"Path": "05 Baza Wiedzy/nowy.md", "Content": "x"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_write.get("decision"), "deny")
        self.assertEqual(res_write.get("reason"), DENY_REASON_WRITE)

        # Katalog o wspólnym prefiksie spoza pokoju wiedzy nadal zablokowany
        res_prefix = evaluate_pre_tool(
            {
                "toolCall": {"name": "read_file", "args": {"Path": "05 Baza Wiedzy_backup/sekret.md"}},
                "transcriptPath": str(self.coord_transcript),
            },
            vault_root=self.temp_vault,
            state_file=self.state_file,
        )
        self.assertEqual(res_prefix.get("decision"), "deny")
        self.assertEqual(res_prefix.get("reason"), DENY_REASON_READ_WHITELIST)


if __name__ == "__main__":
    unittest.main()
