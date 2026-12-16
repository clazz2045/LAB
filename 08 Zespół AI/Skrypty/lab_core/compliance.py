"""lab_core.compliance - Audyt zgodności sesji głównej z Regułą 8 (detekcja PO FAKCIE).

Skanuje transcript.jsonl sesji głównej (Koordynatora). Obsługuje dwa schematy:
  - Antigravity: kroki z polami source / tool_calls / step_index (wywołanie: invoke_subagent),
  - Claude Code: linie z polem message.content[] i blokami tool_use (wywołanie subagenta: "Agent").
Naruszenie:
  - więcej niż MAX_READS_BEFORE_INVOKE odczytów plików przed pierwszym `invoke_subagent`,
  - jakiekolwiek wywołanie narzędzia zapisu (write_file/edit_file/...) w sesji głównej.

Ograniczenie: to wykrycie po fakcie, a nie blokada. Koordynator może pominąć uruchomienie audytu;
dlatego `checkpoint.py` uruchamia go automatycznie i wymaga adnotacji naruszenia.

Standard: 100% Python Standard Library (Zero-Pip).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from lab_core.config import ConfigError, ConfigManager
from lab_core.constants import COORDINATOR_READ_LIMIT
from lab_core.env import EnvironmentError as LabEnvError, find_vault_root
from lab_core.pre_tool_guard import (
    _extract_patch_paths,
    is_allowed_coordinator_write,
    is_internal_session_file,
)

sys.dont_write_bytecode = True

MAX_READS_BEFORE_INVOKE = COORDINATOR_READ_LIMIT

READ_TOOLS = frozenset({
    "read_file", "view_file", "grep", "grep_search", "find", "find_by_name",
    "list_dir", "codebase_search", "glob", "search_files",
})
WRITE_TOOLS = frozenset({
    "write_file", "edit_file", "replace_file_content", "multi_replace_file_content",
    "create_file", "delete_file",
})
SHELL_READ_COMMANDS = frozenset({"cat", "head", "tail", "grep", "rg", "find", "ls", "less", "sed", "awk", "wc"})
SHELL_TOOLS = frozenset({"run_command", "Bash"})
INVOKE_TOOL = "invoke_subagent"
# Schemat Claude Code (nazwy narzędzi wbudowanych)
CC_INVOKE_TOOL = "Agent"
CC_READ_TOOLS = frozenset({"Read", "Grep", "Glob", "LS"})
CC_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})


def transcript_files(transcript_path: Path) -> List[Path]:
    """Preferuje transcript_full.jsonl (pełne pola), a w razie braku transcript.jsonl."""
    p = Path(transcript_path)
    full = p.parent / "transcript_full.jsonl"
    out: List[Path] = []
    if full.is_file() and os.access(full, os.R_OK):
        out.append(full)
    if p.is_file() and os.access(p, os.R_OK):
        out.append(p)
    return out


def iter_steps(path: Path) -> Iterator[Dict[str, Any]]:
    """Iteruje poprawne kroki JSONL (nieczytelne linie są pomijane)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            yield data


def _call_args(tc: Dict[str, Any]) -> Dict[str, Any]:
    for key in ("args", "arguments", "input", "parameters"):
        val = tc.get(key)
        if isinstance(val, dict):
            return val
        if isinstance(val, str):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
    return {}


def _is_claude_code_step(step: Dict[str, Any]) -> bool:
    return isinstance(step.get("message"), dict)


def _is_antigravity_step(step: Dict[str, Any]) -> bool:
    return isinstance(step.get("tool_calls"), list) or "source" in step


def step_tool_calls(step: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Wywołania narzędzi jednego kroku (oba schematy), znormalizowane do dict z kluczami name + input/args.

    Claude Code: bloki tool_use w wiadomości asystenta (wynik narzędzia/tool_result jest pomijany).
    Antigravity: lista tool_calls.
    """
    if _is_claude_code_step(step):
        msg = step["message"]
        content = msg.get("content")
        if msg.get("role") != "assistant" or not isinstance(content, list):
            return []
        out: List[Dict[str, Any]] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                inp = block.get("input")
                out.append({"name": str(block.get("name") or ""), "input": inp if isinstance(inp, dict) else {}})
        return out
    calls = step.get("tool_calls")
    if not isinstance(calls, list):
        return []
    return [tc for tc in calls if isinstance(tc, dict)]


def iter_tool_calls(path: Path) -> Iterator[Tuple[int, Dict[str, Any]]]:
    """Iteruje (step_index, tool_call) wyłącznie z kroków modelu (nie systemu/użytkownika)."""
    for n, step in enumerate(iter_steps(path)):
        if _is_claude_code_step(step):
            for tc in step_tool_calls(step):
                yield n, tc
            continue
        if step.get("source") in ("USER_EXPLICIT", "SYSTEM"):
            continue
        calls = step.get("tool_calls")
        if not isinstance(calls, list):
            continue
        idx = step.get("step_index", n)
        for tc in calls:
            if isinstance(tc, dict):
                yield int(idx) if isinstance(idx, int) else n, tc


def classify_call(tc: Dict[str, Any]) -> str:
    """Zwraca 'invoke' | 'read' | 'write' | 'other'."""
    name = str(tc.get("name") or tc.get("tool_name") or "")
    if name in (INVOKE_TOOL, CC_INVOKE_TOOL):
        return "invoke"
    if name in WRITE_TOOLS or name in CC_WRITE_TOOLS:
        return "write"
    if name in READ_TOOLS or name in CC_READ_TOOLS:
        return "read"
    if name in SHELL_TOOLS:
        args = _call_args(tc)
        cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
        try:
            first = shlex.split(cmd)[0] if cmd else ""
        except ValueError:
            first = cmd.split()[0] if cmd.split() else ""
        if os.path.basename(first) in SHELL_READ_COMMANDS:
            return "read"
    return "other"


def _resolve_vault_root(vault_root: Optional[Path]) -> Path:
    if vault_root is not None:
        return Path(vault_root).resolve()
    try:
        return find_vault_root().resolve()
    except LabEnvError:
        return Path.cwd().resolve()


def _resolve_read_limit(vault_root: Optional[Path], read_limit: Optional[int]) -> int:
    if read_limit is not None and read_limit > 0:
        return int(read_limit)
    if vault_root is not None:
        try:
            cfg = ConfigManager(vault_root=Path(vault_root))
            val = int(cfg.coordinator_guard.coordinator_read_limit)
            if val > 0:
                return val
        except (ConfigError, OSError, ValueError):
            pass
    return COORDINATOR_READ_LIMIT


def _extract_tool_target_path(tc: Dict[str, Any]) -> str:
    args = _call_args(tc)
    return str(
        args.get("Path")
        or args.get("path")
        or args.get("file_path")
        or args.get("FilePath")
        or args.get("TargetFile")
        or args.get("AbsolutePath")
        or ""
    ).strip()


def _is_user_turn_step(step: Dict[str, Any]) -> bool:
    if _is_claude_code_step(step):
        msg = step["message"]
        if msg.get("role") != "user":
            return False
        content = msg.get("content")
        if isinstance(content, str):
            return bool(content.strip())
        if isinstance(content, list):
            return any(not (isinstance(b, dict) and b.get("type") == "tool_result") for b in content)
        return False
    return step.get("source") == "USER_EXPLICIT" or step.get("type") == "USER_INPUT"


def _is_allowed_write_call(tc: Dict[str, Any], root: Path) -> bool:
    args = _call_args(tc)
    raw_path = _extract_tool_target_path(tc)
    patch_text = str(args.get("patch") or args.get("input") or args.get("diff") or "")
    patch_paths = _extract_patch_paths(patch_text) if patch_text else []
    all_targets = ([raw_path] if raw_path else []) + patch_paths
    if not all_targets:
        return False
    return all(is_allowed_coordinator_write(p, root) for p in all_targets)


def check_session_compliance(
    transcript_path: Path,
    vault_root: Optional[Path] = None,
    read_limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Skanuje transkrypt sesji głównej. Zwraca raport z listą naruszeń."""
    tpath = Path(transcript_path)
    files = transcript_files(tpath)
    report: Dict[str, Any] = {
        "transcript": str(tpath),
        "readable": bool(files),
        "reads_before_first_invoke": 0,
        "invoke_count": 0,
        "write_calls": 0,
        "violations": [],
        "status": "unknown",
    }
    if not files:
        report["violations"].append("Brak lub nieczytelny transkrypt - audyt niemożliwy (fail-closed).")
        report["status"] = "violation"
        return report
    if not any(_is_claude_code_step(s) or _is_antigravity_step(s) for s in iter_steps(files[0])):
        report["violations"].append("Nierozpoznany schemat transkryptu - audyt niemożliwy (fail-closed).")
        report["status"] = "violation"
        return report

    root = _resolve_vault_root(vault_root)
    limit = _resolve_read_limit(vault_root, read_limit)

    reads_before_first_invoke = 0
    consecutive_reads = 0
    max_consecutive_reads = 0
    invoked = False
    writes: List[str] = []

    for n, step in enumerate(iter_steps(files[0])):
        if _is_user_turn_step(step):
            consecutive_reads = 0
            continue
        if not _is_claude_code_step(step) and step.get("source") in ("USER_EXPLICIT", "SYSTEM"):
            continue

        raw_idx = step.get("step_index", n)
        step_idx = int(raw_idx) if isinstance(raw_idx, int) else n
        for tc in step_tool_calls(step):
            kind = classify_call(tc)
            if kind == "invoke":
                invoked = True
                consecutive_reads = 0
                report["invoke_count"] += 1
            elif kind == "read":
                raw_path = _extract_tool_target_path(tc)
                if raw_path and is_internal_session_file(raw_path, root):
                    continue
                consecutive_reads += 1
                if consecutive_reads > max_consecutive_reads:
                    max_consecutive_reads = consecutive_reads
                if not invoked:
                    reads_before_first_invoke += 1
            elif kind == "write":
                if not _is_allowed_write_call(tc, root):
                    writes.append(f"krok {step_idx}: {tc.get('name')}")

    report["reads_before_first_invoke"] = reads_before_first_invoke
    report["write_calls"] = len(writes)

    if max_consecutive_reads > limit:
        report["violations"].append(
            f"{max_consecutive_reads} kolejnych odczytów plików (limit {limit})."
            + ("" if report["invoke_count"] else " Brak jakiegokolwiek invoke_subagent w sesji.")
        )
    if writes:
        report["violations"].append(
            f"{len(writes)} zapisów plików w sesji głównej ({'; '.join(writes[:5])})."
        )
    report["status"] = "violation" if report["violations"] else "ok"
    return report


def _is_safe_session_id(sid: str) -> bool:
    """Sprawdza, czy identyfikator sesji nie zawiera znaków trawersowania ścieżki."""
    return bool(sid) and "/" not in sid and "\\" not in sid and ".." not in sid


def _conversation_id_from_metadata() -> str:
    """Odczytuje conversationId z zmiennej ANTIGRAVITY_SOURCE_METADATA (JSON)."""
    raw = os.environ.get("ANTIGRAVITY_SOURCE_METADATA", "").strip()
    if not raw:
        return ""
    try:
        meta = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return ""
    if not isinstance(meta, dict):
        return ""
    tool_meta = meta.get("tool")
    cid = ""
    if isinstance(tool_meta, dict):
        cid = str(tool_meta.get("conversationId") or "").strip()
    if not cid:
        cid = str(meta.get("conversationId") or "").strip()
    return cid if _is_safe_session_id(cid) else ""


def allowed_transcript_roots() -> Tuple[Path, ...]:
    """Katalogi, w których wolno czytać transkrypty: Claude Code, Antigravity (brain/) i Codex CLI."""
    home = Path.home()
    roots: List[Path] = [
        home / ".claude" / "projects",
        home / ".gemini" / "antigravity" / "brain",
        home / ".codex" / "sessions",
    ]
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    if codex_home:
        cand = Path(codex_home).expanduser() / "sessions"
        if cand not in roots:
            roots.append(cand)
    return tuple(roots)


def transcript_path_rejection(path: Path) -> Optional[str]:
    """None, jeśli ścieżka (po realpath) leży w dozwolonym katalogu; inaczej powód odrzucenia (fail-closed)."""
    try:
        real = Path(path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        return f"nie można rozwiązać ścieżki ({exc})"
    for root in allowed_transcript_roots():
        try:
            if real.is_relative_to(root.resolve()):
                return None
        except OSError:
            continue
    roots = ", ".join(str(r) for r in allowed_transcript_roots())
    return f"ścieżka {real} leży poza dozwolonymi katalogami transkryptów ({roots})"


def missing_transcript_report(reason: str = "Brak ścieżki transkryptu sesji głównej - audyt niemożliwy (fail-closed).") -> Dict[str, Any]:
    """Raport Reguły 8 dla sesji bez transkryptu: jawne naruszenie, nigdy pusty wynik ani 'ok'."""
    return {
        "transcript": "",
        "readable": False,
        "reads_before_first_invoke": 0,
        "invoke_count": 0,
        "write_calls": 0,
        "violations": [reason],
        "status": "violation",
    }


def session_transcript_from_harness(brain_dir: Optional[Path] = None) -> Optional[Path]:
    """Transkrypt bieżącej sesji wg ANTIGRAVITY_CONVERSATION_ID lub ANTIGRAVITY_SOURCE_METADATA."""
    cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not _is_safe_session_id(cid):
        cid = _conversation_id_from_metadata()
    if not _is_safe_session_id(cid):
        return None
    base = Path(brain_dir).expanduser().resolve() if brain_dir else (Path.home() / ".gemini" / "antigravity" / "brain")
    cand = base / cid / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        if cand.is_file() and os.access(cand, os.R_OK):
            return cand
    except OSError:
        return None
    return None


def claude_code_transcript_from_env(project_dir: Optional[Path] = None, home_dir: Optional[Path] = None) -> Optional[Path]:
    """Transkrypt Claude Code: ~/.claude/projects/<zakodowany-katalog>/<CLAUDE_CODE_SESSION_ID>.jsonl.

    Sprawdza katalog roboczy (lub jawny project_dir), a gdy ten nie pasuje — fallback na find_vault_root().
    """
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not _is_safe_session_id(sid):
        return None
    base = Path(home_dir).expanduser() if home_dir else Path.home()
    candidates: List[Path] = []
    if project_dir is not None:
        candidates.append(Path(project_dir).expanduser().resolve())
    else:
        cwd_res = Path.cwd().resolve()
        candidates.append(cwd_res)
        try:
            vault_res = find_vault_root().resolve()
            if vault_res != cwd_res:
                candidates.append(vault_res)
        except LabEnvError:
            pass
    for proj in candidates:
        encoded = re.sub(r"[^A-Za-z0-9]", "-", str(proj))
        cand = base / ".claude" / "projects" / encoded / f"{sid}.jsonl"
        try:
            if cand.is_file() and os.access(cand, os.R_OK):
                return cand
        except OSError:
            continue
    return None


def codex_transcript_from_env(sessions_dir: Optional[Path] = None, home_dir: Optional[Path] = None) -> Optional[Path]:
    """Transkrypt OpenAI Codex CLI: ~/.codex/sessions/**/rollout-*<CODEX_THREAD_ID>*.jsonl."""
    tid = os.environ.get("CODEX_THREAD_ID", "").strip()
    if not _is_safe_session_id(tid):
        return None
    bases: List[Path] = []
    if sessions_dir is not None:
        bases.append(Path(sessions_dir).expanduser().resolve())
    else:
        codex_home = os.environ.get("CODEX_HOME", "").strip()
        if codex_home:
            bases.append(Path(codex_home).expanduser() / "sessions")
        base_home = Path(home_dir).expanduser() if home_dir else Path.home()
        default_sessions = base_home / ".codex" / "sessions"
        if default_sessions not in bases:
            bases.append(default_sessions)

    matches: List[Tuple[float, Path]] = []
    for base in bases:
        try:
            if not base.is_dir():
                continue
            for p in base.rglob("rollout-*.jsonl"):
                try:
                    if tid in p.name and p.is_file() and os.access(p, os.R_OK):
                        matches.append((p.stat().st_mtime, p))
                except (PermissionError, OSError):
                    continue
        except (PermissionError, OSError):
            continue
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def find_session_transcript() -> Optional[Path]:
    """Transkrypt sesji głównej: LAB_TRANSCRIPT_PATH, Claude Code, Codex CLI, potem sesja harnessu.

    Bez zgadywania 'najnowszego'. Jawnie wskazany LAB_TRANSCRIPT_PATH, który nie istnieje, daje None (fail-closed).
    """
    env = os.environ.get("LAB_TRANSCRIPT_PATH")
    if env:
        p = Path(env).expanduser().resolve()
        rejection = transcript_path_rejection(p)
        if rejection is not None:
            print(f"[compliance] LAB_TRANSCRIPT_PATH odrzucony: {rejection}", file=sys.stderr)
            return None
        try:
            if p.is_file() and os.access(p, os.R_OK):
                return p
        except OSError:
            return None
        return None
    cc = claude_code_transcript_from_env()
    if cc is not None:
        return cc
    codex = codex_transcript_from_env()
    if codex is not None:
        return codex
    return session_transcript_from_harness()


def _session_id_from_transcript_path(path: Path) -> str:
    """Wyprowadza identyfikator sesji ze ścieżki transkryptu."""
    p = Path(path)
    if p.name in ("transcript.jsonl", "transcript_full.jsonl") and p.parent.name == "logs" and p.parent.parent.name == ".system_generated":
        cid = p.parent.parent.parent.name.strip()
        if _is_safe_session_id(cid):
            return cid
    stem = p.stem.strip()
    return stem if _is_safe_session_id(stem) else ""


def resolve_session_id(transcript_path: Optional[Path] = None) -> str:
    """Deterministycznie zwraca ID bieżącej sesji (env harnessu / Codex / stem transkryptu)."""
    cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if _is_safe_session_id(cid):
        return cid
    meta_cid = _conversation_id_from_metadata()
    if meta_cid:
        return meta_cid
    codex_tid = os.environ.get("CODEX_THREAD_ID", "").strip()
    if _is_safe_session_id(codex_tid):
        return codex_tid
    tp = Path(transcript_path) if transcript_path is not None else find_session_transcript()
    if tp is not None:
        return _session_id_from_transcript_path(tp)
    return ""


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Audyt zgodności sesji głównej (Reguła 8, po fakcie).")
    parser.add_argument("--transcript-path", default=None, help="transcript.jsonl sesji głównej (lub LAB_TRANSCRIPT_PATH)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    path: Optional[Path] = None
    if args.transcript_path:
        path = Path(args.transcript_path).expanduser().resolve()
        rejection = transcript_path_rejection(path)
        if rejection is not None:
            print(f"[compliance] --transcript-path odrzucony: {rejection}", file=sys.stderr)
            return 2
    else:
        path = find_session_transcript()
    if path is None:
        print("[compliance] Brak ścieżki transkryptu (--transcript-path / LAB_TRANSCRIPT_PATH).", file=sys.stderr)
        return 2
    vault_root: Optional[Path] = None
    try:
        vault_root = find_vault_root()
    except LabEnvError:
        vault_root = None
    report = check_session_compliance(path, vault_root=vault_root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"[compliance] {report['status'].upper()} (odczyty przed invoke: {report['reads_before_first_invoke']}, zapisy: {report['write_calls']})")
        for v in report["violations"]:
            print(f"  - {v}")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
