#!/usr/bin/env python3
"""
subagent_gate.py - Twarda bramka destylatu SAT subagentów LAB 3.0 (Reguła 8 w kodzie)

Użycie (destylat z pliku; hash i id subagenta są WYMAGANE):
    python3 subagent_gate.py --file destylat.md --print-sha
    python3 subagent_gate.py --agent Klara --task-type research --file destylat.md \\
        --subagent-id <conversation_id> --sha256 <hash>

Działanie (Faza 6, fail-closed): waliduje destylat (limit 600 tokenów, sekcje Fakty/Wnioski/Rekomendacje,
brak surowych zrzutów) ORAZ wiąże go z subagentem: w transkrypcie sesji rodzica musi istnieć wiadomość systemowa
(SYSTEM_MESSAGE, sender=<subagent-id>) zawierająca identyczny tekst, a wcześniej wywołanie invoke_subagent
zgodne z rolą --agent. Brak/nieczytelny transkrypt = odrzucenie. Wynik trafia do rejestru subagent_dispatches
(lab_master.db) i kod wyjścia: 0 (accepted) / 1 (rejected).

Ograniczenie: powiązanie opiera się na tym, że harness zapisuje wiadomości subagentów jako kroki SYSTEM
w transkrypcie rodzica; nie chroni przed Koordynatorem z dostępem do zapisu transkryptu (zależność od hosta).

Standard: 100% Python Standard Library (Zero-Pip).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

_scripts_dir = Path(__file__).resolve().parent.parent
if str(_scripts_dir) not in sys.path:
    sys.path.insert(0, str(_scripts_dir))

from lab_core import ConfigManager, find_vault_root
from lab_core.compliance import (
    CC_INVOKE_TOOL,
    INVOKE_TOOL,
    _call_args,
    claude_code_transcript_from_env,
    codex_transcript_from_env,
    iter_steps,
    resolve_session_id,
    session_transcript_from_harness,
    step_tool_calls,
    transcript_files,
    transcript_path_rejection,
)
from lab_core.distillate import (
    MAX_DISTILLATE_TOKENS,
    _strip_diacritics,
    estimate_tokens,
    validate_dispatch_guard,
    validate_sat_distillate,
)
from lab_core.markdown import normalize_nfc
from lab_core.schema import init_master_db, log_subagent_dispatch, open_master_db_readonly
from lab_core.skills import (
    discover_environment_skills,
    discover_skills,
    read_project_skill_config,
)

MASTER_DB_NAME = "lab_master.db"

_SENDER_RE = re.compile(r"\bsender=(\S+)")
_BODY_RE = re.compile(r"\bcontent=(.*?)(?:\n?</SYSTEM_MESSAGE>\s*)?$", re.DOTALL)
_MSG_HEADER_RE = re.compile(r"^[ \t]*\[Message\][^\n]*?\bsender=(\S+)[^\n]*?\bcontent=", re.MULTILINE)
_END_SYS_TAG_RE = re.compile(r"\r?\n?</SYSTEM_MESSAGE>(?=[ \t]*(?:\r?\n|$))")
_NEXT_MSG_RE = re.compile(r"(?:\r?\n)(?:<SYSTEM_MESSAGE>\r?\n)?\[Message\]\s+timestamp=\S+\s+sender=")
_VERDICT_RE = re.compile(r"quality\s+gate\s*:?\s*(pass|fail)\b", re.IGNORECASE)


def normalize_distillate(text: str) -> str:
    """Normalizacja do porównań/hasha: LF, bez białych znaków na krańcach linii i tekstu."""
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def distillate_sha256(text: str) -> str:
    return hashlib.sha256(normalize_distillate(text).encode("utf-8")).hexdigest()


def _accept_transcripts(paths: List[Path]) -> List[Path]:
    """Filtr fail-closed: zostawia tylko ścieżki, które po realpath leżą w allowed_transcript_roots (compliance)."""
    out: List[Path] = []
    for p in paths:
        rejection = transcript_path_rejection(p)
        if rejection is None:
            out.append(p)
        else:
            print(f"[subagent_gate] transkrypt odrzucony: {rejection}", file=sys.stderr)
    return out


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def candidate_transcripts(explicit: Optional[Path] = None, brain_dir: Optional[Path] = None) -> List[Path]:
    """Lista czytelnych transkryptów do przeszukania (jawny > LAB_TRANSCRIPT_PATH > Claude Code > Codex CLI > harness > brain/).

    Każda kandydująca ścieżka przechodzi przez compliance.transcript_path_rejection.
    Unika zawodnego base_dir.glob(...) na macOS sandboxie (bezpośrednie iterdir() z obsługą PermissionError/OSError).
    """
    if explicit is not None:
        try:
            p = Path(explicit).expanduser().resolve()
            return _accept_transcripts([p]) if p.is_file() and os.access(p, os.R_OK) else []
        except OSError:
            return []
    env_override = os.environ.get("LAB_TRANSCRIPT_PATH")
    if env_override:
        try:
            p = Path(env_override).expanduser().resolve()
            return _accept_transcripts([p]) if p.is_file() and os.access(p, os.R_OK) else []
        except OSError:
            return []
    cc = claude_code_transcript_from_env()
    if cc is not None:
        return _accept_transcripts([cc])
    codex = codex_transcript_from_env()
    if codex is not None:
        return _accept_transcripts([codex])
    harness = session_transcript_from_harness(brain_dir)
    if harness is not None:
        return _accept_transcripts([harness])

    base_dir = Path(brain_dir).expanduser().resolve() if brain_dir else (Path.home() / ".gemini" / "antigravity" / "brain")
    found: List[Path] = []
    try:
        if not base_dir.is_dir():
            return []
        for entry in base_dir.iterdir():
            try:
                if not entry.is_dir():
                    continue
                cand = entry / ".system_generated" / "logs" / "transcript.jsonl"
                if cand.is_file() and os.access(cand, os.R_OK):
                    found.append(cand)
            except (PermissionError, OSError):
                continue
    except (PermissionError, OSError):
        return []
    ordered = sorted(found, key=_safe_mtime, reverse=True)
    return _accept_transcripts(ordered)


def _step_text(step: Dict[str, Any]) -> str:
    return json.dumps(step, ensure_ascii=False)


def _is_system_message(step: Dict[str, Any]) -> bool:
    return step.get("source") == "SYSTEM" and str(step.get("type", "")).upper() == "SYSTEM_MESSAGE"


def _collect_strings(val: Any, out: List[str]) -> None:
    """Rekurencyjnie zbiera niepuste stringi z zagnieżdżonych struktur dict/list."""
    if isinstance(val, str):
        if val:
            out.append(val)
    elif isinstance(val, list):
        for item in val:
            _collect_strings(item, out)
    elif isinstance(val, dict):
        for v in val.values():
            _collect_strings(v, out)


def _iter_tool_response_texts(step: Dict[str, Any]) -> List[str]:
    """Zwraca teksty z pól toolResponse/tool_response w kroku MODEL (na poziomie kroku i tool_calls)."""
    if step.get("source") != "MODEL":
        return []
    out: List[str] = []
    for key in ("toolResponse", "tool_response"):
        if key in step:
            _collect_strings(step.get(key), out)
    calls = step.get("tool_calls")
    if isinstance(calls, list):
        for tc in calls:
            if not isinstance(tc, dict):
                continue
            for key in ("toolResponse", "tool_response"):
                if key in tc:
                    _collect_strings(tc.get(key), out)
    return out


def _extract_message_bodies_from_text(text: str, subagent_id: str) -> List[str]:
    """Wyciąga treści bloków `[Message] ... sender=<subagent_id> ... content=...` bez tagu `</SYSTEM_MESSAGE>`."""
    bodies: List[str] = []
    pos = 0
    while pos < len(text):
        m = _MSG_HEADER_RE.search(text, pos)
        if not m:
            break
        rest_start = m.end()
        rest = text[rest_start:]
        end_pos = len(rest)
        end_tag = _END_SYS_TAG_RE.search(rest)
        if end_tag and end_tag.start() < end_pos:
            end_pos = end_tag.start()
        next_msg = _NEXT_MSG_RE.search(rest)
        if next_msg and next_msg.start() < end_pos:
            end_pos = next_msg.start()
        if m.group(1) == subagent_id:
            bodies.append(rest[:end_pos])
        if end_tag and end_tag.start() == end_pos:
            pos = rest_start + end_tag.end()
        else:
            pos = rest_start + end_pos
    return bodies


def _extract_system_message_body(step: Dict[str, Any], subagent_id: str) -> Optional[str]:
    """Zwraca treść (body) wiadomości systemowej od subagent_id lub None."""
    if not _is_system_message(step):
        return None
    content = str(step.get("content", ""))
    bodies = _extract_message_bodies_from_text(content, subagent_id)
    if bodies:
        return bodies[-1]
    m = _SENDER_RE.search(content)
    if not m or m.group(1) != subagent_id:
        return None
    body_m = _BODY_RE.search(content[content.find("content="):]) if "content=" in content else None
    return body_m.group(1) if body_m else content


def _extract_step_message_bodies(step: Dict[str, Any], subagent_id: str) -> List[str]:
    """Zwraca treści wiadomości od subagent_id z kroku SYSTEM_MESSAGE lub toolResponse w kroku MODEL."""
    if _is_system_message(step):
        content = str(step.get("content", ""))
        bodies = _extract_message_bodies_from_text(content, subagent_id)
        if bodies:
            return bodies
        legacy = _extract_system_message_body(step, subagent_id)
        return [legacy] if legacy is not None else []
    if step.get("source") == "MODEL":
        out: List[str] = []
        for resp_text in _iter_tool_response_texts(step):
            out.extend(_extract_message_bodies_from_text(resp_text, subagent_id))
        return out
    return []


def find_bound_message(steps: List[Dict[str, Any]], subagent_id: str, text: str) -> Optional[int]:
    """Zwraca indeks kroku (SYSTEM_MESSAGE lub toolResponse w MODEL) od subagent_id zawierającego identyczny destylat."""
    want = normalize_distillate(text)
    if not want:
        return None
    for i, step in enumerate(steps):
        for body in _extract_step_message_bodies(step, subagent_id):
            if want in normalize_distillate(body):
                return i
    return None


def find_latest_subagent_message(transcripts: List[Path], subagent_id: str) -> Optional[str]:
    """Wyszukuje najnowszą wiadomość od subagent_id (SYSTEM_MESSAGE lub toolResponse w MODEL) w transkryptach rodzica."""
    for tpath in transcripts:
        for fpath in transcript_files(tpath):
            steps = list(iter_steps(fpath))
            for step in reversed(steps):
                bodies = _extract_step_message_bodies(step, subagent_id)
                if bodies:
                    return normalize_distillate(bodies[-1])
    return None


def _invoke_fields(step: Dict[str, Any]) -> List[str]:
    """Pola wywołań subagenta w kroku: Role/TypeName/Prompt (invoke_subagent) lub subagent_type/description/prompt (Claude Code 'Agent')."""
    out: List[str] = []
    for tc in step_tool_calls(step):
        name = tc.get("name") or tc.get("tool_name")
        args = _call_args(tc)
        if name == INVOKE_TOOL:
            out.append(" ".join(str(args.get(k, "")) for k in ("Role", "TypeName", "Prompt")))
        elif name == CC_INVOKE_TOOL:
            out.append(" ".join(str(args.get(k, "")) for k in ("subagent_type", "description", "prompt")))
    return out


def _agent_tokens(*names: str) -> List[str]:
    tokens: List[str] = []
    for n in names:
        t = _strip_diacritics(str(n)).lower().strip()
        if not t:
            continue
        tokens.append(t[:-1] if len(t) >= 5 else t)
    return tokens


def verify_distillate_binding(
    transcripts: List[Path],
    subagent_id: str,
    text: str,
    agent_names: Tuple[str, ...],
) -> Tuple[bool, List[str]]:
    """Weryfikuje powiązanie destylatu z subagentem w transkrypcie rodzica. Zwraca (ok, problemy)."""
    if not transcripts:
        return False, ["Brak lub nieczytelny transkrypt sesji (fail-closed): nie można zweryfikować źródła destylatu."]
    problems: List[str] = []
    for tpath in transcripts:
        for fpath in transcript_files(tpath):
            steps = list(iter_steps(fpath))
            msg_idx = find_bound_message(steps, subagent_id, text)
            if msg_idx is None:
                continue
            # Identyczny tekst przyszedł od tego nadawcy. Sprawdź wcześniejsze invoke_subagent zgodne z rolą.
            first_seen = next((i for i, st in enumerate(steps) if subagent_id in _step_text(st)), msg_idx)
            invokes: List[str] = []
            for st in steps[: first_seen + 1]:
                if st.get("source") in ("USER_EXPLICIT", "SYSTEM"):
                    continue
                invokes.extend(_invoke_fields(st))
            if not invokes:
                return False, ["Brak wywołania 'invoke_subagent' poprzedzającego wiadomość subagenta w transkrypcie."]
            haystacks = [_strip_diacritics(f).lower() for f in invokes]
            tokens = _agent_tokens(*agent_names)
            if tokens and not any(tok in h for tok in tokens for h in haystacks):
                return False, [
                    f"--agent ({', '.join(agent_names)}) niezgodny z rolą/TypeName w invoke_subagent powiązanym z subagentem {subagent_id}."
                ]
            return True, []
    problems.append(
        "Brak w transkrypcie wiadomości od subagenta "
        f"{subagent_id} z identycznym tekstem destylatu (tekst zrekonstruowany, zmieniony lub od innego nadawcy)."
    )
    return False, problems


def _cc_content_blocks(step: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Bloki content[] kroku Claude Code (tool_use w wiadomości asystenta, tool_result w wiadomości użytkownika).

    Tylko kanoniczne rekordy type=user/assistant: rekordy migawek żądań API (api-request-*) powtarzają te same
    bloki i nie mogą liczyć się jako dodatkowe wywołania/wyniki (inaczej każde wywołanie byłoby niejednoznaczne).
    """
    if step.get("type") not in ("user", "assistant"):
        return []
    msg = step.get("message")
    if not isinstance(msg, dict) or not isinstance(msg.get("content"), list):
        return []
    return [b for b in msg["content"] if isinstance(b, dict)]


def _cc_result_text(block: Dict[str, Any]) -> Optional[str]:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if parts:
            return "\n".join(parts)
    return None


def _is_cc_transcript(transcripts: List[Path]) -> bool:
    """Schemat Claude Code wykryty po kroku z polem message (ta sama reguła co compliance._is_claude_code_step)."""
    for tpath in transcripts:
        for step in iter_steps(tpath):
            if isinstance(step.get("message"), dict):
                return True
    return False


def _cc_resolve(
    transcripts: List[Path], tool_use_id: str
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[str]]:
    """Wiąże wywołanie Agent (tool_use o id) z jego wynikiem (tool_result o tool_use_id) w transkryptach Claude Code.

    Akceptowany jest wyłącznie układ: dokładnie jeden tool_use o tym id (name == 'Agent') oraz dokładnie jeden
    tool_result o tym id, występujący później w tym samym pliku i bez is_error. Brak, wielokrotność lub
    niejednoznaczność = (None, None, problemy) (fail-closed).
    """
    sid = str(tool_use_id or "").strip()
    if not sid:
        return None, None, ["Brak tool_use_id wywołania Agent (fail-closed)."]
    uses: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    for tpath in transcripts:
        for i, step in enumerate(iter_steps(tpath)):
            for block in _cc_content_blocks(step):
                btype = block.get("type")
                if btype == "tool_use" and str(block.get("id") or "") == sid:
                    inp = block.get("input")
                    uses.append({"file": tpath, "idx": i, "name": str(block.get("name") or ""),
                                 "input": inp if isinstance(inp, dict) else {}})
                elif btype == "tool_result" and str(block.get("tool_use_id") or "") == sid:
                    results.append({"file": tpath, "idx": i, "is_error": bool(block.get("is_error")),
                                    "text": _cc_result_text(block)})
    if len(uses) != 1:
        return None, None, [f"Wywołań narzędzia o tool_use_id {sid} w transkryptach: {len(uses)} (wymagane dokładnie 1)."]
    call = uses[0]
    if call["name"] != CC_INVOKE_TOOL:
        return None, None, [f"tool_use {sid} nie jest wywołaniem '{CC_INVOKE_TOOL}' (jest: '{call['name']}')."]
    if len(results) != 1:
        return None, None, [
            f"Wyników tool_result dla wywołania Agent {sid}: {len(results)} (wymagane dokładnie 1; brak lub wiele = odmowa)."
        ]
    res = results[0]
    if res["file"] != call["file"] or res["idx"] <= call["idx"]:
        return None, None, ["tool_result nie występuje po wywołaniu Agent w tym samym transkrypcie."]
    if res["is_error"]:
        return None, None, [f"tool_result wywołania Agent {sid} oznaczony jako błąd (is_error)."]
    if res["text"] is None:
        return None, None, [f"tool_result wywołania Agent {sid} nie zawiera tekstu."]
    return call, res, []


def find_cc_agent_result(transcripts: List[Path], tool_use_id: str) -> Optional[str]:
    """Znormalizowana treść tool_result powiązanego z wywołaniem Agent (None przy braku/niejednoznaczności)."""
    _call, res, _problems = _cc_resolve(transcripts, tool_use_id)
    return normalize_distillate(res["text"]) if res is not None and res["text"] is not None else None


def verify_cc_distillate_binding(
    transcripts: List[Path],
    tool_use_id: str,
    text: str,
    agent_names: Tuple[str, ...],
) -> Tuple[bool, List[str]]:
    """Wiązanie Claude Code: destylat musi być identyczny (po normalizacji, SHA-256) z tool_result wywołania Agent
    o tool_use_id, a subagent_type/description/prompt tego wywołania musi zgadzać się z --agent. Zwraca (ok, problemy)."""
    if not transcripts:
        return False, ["Brak lub nieczytelny transkrypt sesji (fail-closed): nie można zweryfikować źródła destylatu."]
    call, res, problems = _cc_resolve(transcripts, tool_use_id)
    if call is None or res is None:
        return False, problems
    if distillate_sha256(res["text"]) != distillate_sha256(text):
        return False, [
            f"Destylat nie odpowiada treści tool_result wywołania Agent {tool_use_id} "
            "(tekst zrekonstruowany, zmieniony lub z innego źródła)."
        ]
    haystack = _strip_diacritics(
        " ".join(str(call["input"].get(k, "")) for k in ("subagent_type", "description", "prompt"))
    ).lower()
    tokens = _agent_tokens(*agent_names)
    if tokens and not any(tok in haystack for tok in tokens):
        return False, [
            f"--agent ({', '.join(agent_names)}) niezgodny z subagent_type wywołania Agent {tool_use_id}."
        ]
    return True, []


def verify_transcript_has_subagent_call(transcript_path: Path) -> bool:
    """Zgodność wsteczna: czy w transkrypcie jest jakiekolwiek wywołanie invoke_subagent.

    UWAGA: to słaba kontrola (nie wiąże destylatu z subagentem); bramka używa verify_distillate_binding.
    """
    for fpath in transcript_files(Path(transcript_path)):
        for step in iter_steps(fpath):
            if _invoke_fields(step):  # invoke_subagent (Antigravity) lub Agent (Claude Code)
                return True
            if step.get("name") == INVOKE_TOOL or step.get("tool_name") == INVOKE_TOOL:
                return True
    return False


def _resolve_role_keys(config: ConfigManager, agent: str, agent_name: str) -> set[str]:
    """Zbiera znormalizowane identyfikatory roli (role_key oraz assigned_name) dla agenta."""
    keys: set[str] = set()
    for raw in (agent, agent_name):
        norm = normalize_nfc(str(raw or "")).strip().lower()
        if norm:
            keys.add(norm)
    team = config.ai_team
    members = [team.coordinator, team.governance_qa, *team.specialists]
    for member in members:
        rk = normalize_nfc(member.role_key).strip().lower()
        an = normalize_nfc(member.assigned_name).strip().lower()
        if rk in keys or an in keys:
            if rk:
                keys.add(rk)
            if an:
                keys.add(an)
    return keys


def validate_skill_argument(
    root: Path,
    config: ConfigManager,
    agent: str,
    agent_name: str,
    skill_used: str,
    project_dir: Optional[Path] = None,
) -> Tuple[bool, str, Optional[str]]:
    """Waliduje parametr --skill względem skilli skarbca, środowiska i projektu.

    Zwraca (ok, znormalizowany_slug_lub_none, komunikat_bledu).
    Nigdy nie zwraca pustego stringa jako wartości do zapisu w DB.
    """
    role_keys = _resolve_role_keys(config, agent, agent_name)
    shelf_skills = discover_skills(root, config=config)
    valid_slugs: set[str] = set()
    role_available_slugs: set[str] = set()
    shelf_roles_by_key: Dict[str, set[str]] = {}

    for sm in shelf_skills:
        if not sm.valid:
            continue
        slug_norm = normalize_nfc(sm.slug).strip().lower()
        if not slug_norm:
            continue
        valid_slugs.add(slug_norm)
        name_norm = normalize_nfc(sm.name).strip().lower() if sm.name else ""
        if name_norm:
            valid_slugs.add(name_norm)
        skill_roles = {
            normalize_nfc(part).strip().lower()
            for part in str(sm.role or "").split(",")
            if part.strip()
        }
        if skill_roles:
            shelf_roles_by_key.setdefault(slug_norm, set()).update(skill_roles)
            if name_norm:
                shelf_roles_by_key.setdefault(name_norm, set()).update(skill_roles)
        if skill_roles & role_keys:
            role_available_slugs.add(slug_norm)

    try:
        env_skills = discover_environment_skills(root)
        valid_slugs.update(env_skills.keys())
    except OSError:
        pass

    if project_dir is not None:
        proj_cfg = read_project_skill_config(Path(project_dir), vault_root=root)
        for map_role, slugs in proj_cfg.skills_map.items():
            if normalize_nfc(map_role).strip().lower() in role_keys:
                for slug in slugs:
                    s_norm = normalize_nfc(slug).strip().lower()
                    if s_norm:
                        role_available_slugs.add(s_norm)

    raw_skill = normalize_nfc(str(skill_used or "")).strip()
    skill_norm = raw_skill.lower()

    if skill_norm == "none":
        return True, "none", None

    if not skill_norm:
        if role_available_slugs:
            avail = ", ".join(sorted(role_available_slugs))
            return (
                False,
                "none",
                f"Brak parametru --skill dla roli '{agent_name}', która posiada dostępne skille ({avail}). "
                "Podaj '--skill <slug>' lub jawnie '--skill none'.",
            )
        return True, "none", None

    if skill_norm not in valid_slugs:
        return (
            False,
            raw_skill,
            f"Nieznany skill '{raw_skill}' (brak w rejestrze skilli skarbca i środowiska). "
            "Podaj istniejący slug lub '--skill none'.",
        )

    declared_roles = shelf_roles_by_key.get(skill_norm)
    if declared_roles and not (declared_roles & role_keys):
        roles_label = ", ".join(sorted(declared_roles))
        print(
            f"[subagent_gate] UWAGA (cross-role): skill '{raw_skill}' deklaruje rolę '{roles_label}', "
            f"inną niż '{agent_name}'.",
            file=sys.stderr,
        )

    return True, raw_skill, None


def run_gate(
    text: str,
    agent: str,
    task_type: str,
    tokens_used: Optional[int] = None,
    vault_root: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    subagent_id: Optional[str] = None,
    content_sha256: Optional[str] = None,
    enforce_binding: bool = True,
    brain_dir: Optional[Path] = None,
    skill_used: str = "",
    project_dir: Optional[Path] = None,
) -> int:
    """Waliduje destylat, loguje wynik w rejestrze i zwraca kod wyjścia (0 = accepted).

    enforce_binding=False wyłącznie dla testów jednostkowych logiki walidacji (CLI go nie udostępnia).
    Produkcyjnie (domyślnie) wymagane: subagent_id, content_sha256 i transkrypt z wiadomością subagenta.
    """
    root = Path(vault_root).resolve() if vault_root else find_vault_root()
    config = ConfigManager(vault_root=root)
    db_path = root / config.get_room_by_role("sqlite-relational").path / MASTER_DB_NAME
    if not db_path.is_file():
        init_master_db(db_path, instance_name=config.system.instance_name)

    try:
        agent_name = config.get_agent_name(agent)
    except Exception:
        agent_name = agent

    max_tokens = config.get_distillate_limit(task_type)
    ok, problems = validate_sat_distillate(text, max_tokens=max_tokens)
    problems_list = list(problems)

    guard_ok, guard_err = validate_dispatch_guard(agent, agent_name, task_type)
    if not guard_ok and guard_err:
        ok = False
        problems_list.append(guard_err)

    skill_ok, skill_clean, skill_err = validate_skill_argument(
        root, config, agent, agent_name, skill_used, project_dir=project_dir
    )
    if not skill_ok and skill_err:
        ok = False
        problems_list.append(skill_err)

    actual_sha = distillate_sha256(text)
    if enforce_binding:
        if not subagent_id or not str(subagent_id).strip():
            ok = False
            problems_list.append("Brak --subagent-id (conversation_id subagenta): destylat bez powiązania ze źródłem.")
        if not content_sha256:
            ok = False
            problems_list.append("Brak --sha256 treści destylatu (użyj --print-sha).")
        elif content_sha256.strip().lower() != actual_sha:
            ok = False
            problems_list.append("Hash --sha256 nie zgadza się z treścią destylatu (tekst zmieniony po wygenerowaniu hasha).")
        if subagent_id and str(subagent_id).strip():
            transcripts = candidate_transcripts(transcript_path, brain_dir)
            sid = str(subagent_id).strip()
            if _is_cc_transcript(transcripts):
                b_ok, b_problems = verify_cc_distillate_binding(transcripts, sid, text, (agent, agent_name))
            else:
                b_ok, b_problems = verify_distillate_binding(transcripts, sid, text, (agent, agent_name))
            if not b_ok:
                ok = False
                problems_list.extend(b_problems)

    status = "accepted" if ok else "rejected"
    excerpt = text.strip() if ok else "; ".join(problems_list)
    dispatch_note: Optional[str] = None
    if ok:
        verdicts = re.findall(r"quality\s+gate\s*:\s*(pass|fail)\b", text, re.IGNORECASE)
        if verdicts:
            dispatch_note = f"Quality Gate: {verdicts[-1].upper()}"
    session_id_val = resolve_session_id(transcript_path)
    row_id = log_subagent_dispatch(
        db_path, agent_name, task_type, status, tokens_used, excerpt,
        subagent_id=subagent_id if enforce_binding else None,
        content_sha256=actual_sha if enforce_binding else None,
        note=dispatch_note,
        skill_used=skill_clean,
        session_id=session_id_val,
    )

    skill_suffix = f" [skill: {skill_clean}]" if skill_clean else ""
    print(f"[subagent_gate] {agent_name}/{task_type}: {status.upper()} (~{estimate_tokens(text)} tok, wpis #{row_id}){skill_suffix}")
    for problem in problems_list:
        print(f"  - {problem}")
    return 0 if ok else 1


def run_check_only(
    text: str,
    task_type: Optional[str] = None,
    vault_root: Optional[Path] = None,
) -> int:
    """Lokalna walidacja destylatu SAT (format i limit tokenów) bez transkryptu i bez zapisu do DB."""
    try:
        root = Path(vault_root).resolve() if vault_root else find_vault_root()
        config = ConfigManager(vault_root=root)
        max_tokens = config.get_distillate_limit(task_type)
    except Exception:
        max_tokens = MAX_DISTILLATE_TOKENS

    ok, problems = validate_sat_distillate(text, max_tokens=max_tokens)
    tokens = estimate_tokens(text)
    status = "OK" if ok else "REJECTED"
    print(f"[subagent_gate] CHECK-ONLY: {status} (~{tokens} tok, limit {max_tokens})")
    for problem in problems:
        print(f"  - {problem}")
    return 0 if ok else 1


def run_auto_bind(
    agent: str,
    task_type: str,
    subagent_id: str,
    tokens_used: Optional[int] = None,
    vault_root: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    skill_used: str = "",
    project_dir: Optional[Path] = None,
) -> int:
    """Wyszukuje najnowszą wiadomość subagenta w transkrypcie, wylicza SHA-256 i rejestruje destylat."""
    sid = str(subagent_id).strip()
    transcripts = candidate_transcripts(transcript_path, brain_dir)
    if _is_cc_transcript(transcripts):
        extracted = find_cc_agent_result(transcripts, sid)
    else:
        extracted = find_latest_subagent_message(transcripts, sid)
    if extracted is None:
        return run_gate(
            "",
            agent,
            task_type,
            tokens_used=tokens_used,
            vault_root=vault_root,
            transcript_path=transcript_path,
            subagent_id=sid,
            content_sha256=None,
            brain_dir=brain_dir,
            skill_used=skill_used,
            project_dir=project_dir,
        )
    sha = distillate_sha256(extracted)
    return run_gate(
        extracted,
        agent,
        task_type,
        tokens_used=tokens_used,
        vault_root=vault_root,
        transcript_path=transcript_path,
        subagent_id=sid,
        content_sha256=sha,
        brain_dir=brain_dir,
        skill_used=skill_used,
        project_dir=project_dir,
    )


def _extract_audit_verdict(audit_row: Optional[sqlite3.Row]) -> str:
    """Parsuje werdykt pass/fail z audytu Ady (summary_excerpt ma priorytet nad note)."""
    if audit_row is None:
        return "no_audit"
    summary = str(audit_row["summary_excerpt"] or "")
    verdicts = _VERDICT_RE.findall(summary)
    if verdicts:
        return verdicts[-1].lower()
    note = str(audit_row["note"] or "")
    verdicts = _VERDICT_RE.findall(note)
    if verdicts:
        return verdicts[-1].lower()
    return "no_audit"


def _find_matching_audit(session_rows: List[sqlite3.Row], work_idx: int) -> Optional[sqlite3.Row]:
    """Wiąże wywołanie robocze z najbliższym kolejnym Ada/audit (accepted) przed kolejnym wywołaniem tej samej pary."""
    work = session_rows[work_idx]
    work_key = (str(work["agent_name"] or "").strip(), str(work["task_type"] or "").strip())
    for cand in session_rows[work_idx + 1:]:
        cand_agent = str(cand["agent_name"] or "").strip()
        cand_task = str(cand["task_type"] or "").strip()
        if (cand_agent, cand_task) == work_key:
            break
        if cand_agent.lower() == "ada" and cand_task.lower() == "audit" and cand["status"] == "accepted":
            return cand
    return None


def _skill_promotion_status(
    skill_used: str,
    n: int,
    pass_rate: Optional[float],
    none_pass_rate: Optional[float],
) -> str:
    """Wyznacza status promocji skilla zgodnie z regułą z _Księga Governance LAB.md."""
    if n < 5:
        return "za mało danych"
    if skill_used == "none":
        return "grupa kontrolna"
    if pass_rate is None:
        return "brak audytów"
    if none_pass_rate is None:
        return "brak grupy kontrolnej 'none'"
    if pass_rate > none_pass_rate:
        return "lepszy niż 'none' (kandydat do promocji)"
    if pass_rate == none_pass_rate:
        return "równy 'none' (brak poprawy)"
    return "gorszy niż 'none' (do wycofania)"


def evaluate_skills_report(
    db_path: Optional[Path | str] = None,
    from_date: str = "2026-12-01",
    vault_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Raport ewaluacji skilli (read-only) na podstawie subagent_dispatches."""
    if db_path is None:
        root = Path(vault_root).resolve() if vault_root else find_vault_root()
        cfg = ConfigManager(vault_root=root)
        resolved_db = (root / cfg.get_room_by_role("sqlite-relational").path / MASTER_DB_NAME).resolve()
    else:
        resolved_db = Path(db_path).resolve()

    empty_report: Dict[str, Any] = {
        "from_date": from_date,
        "db_path": str(resolved_db),
        "total_dispatches": 0,
        "total_audits": 0,
        "skills": [],
    }
    if not resolved_db.is_file():
        return empty_report

    conn = open_master_db_readonly(resolved_db)
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(subagent_dispatches)").fetchall()}
        if "session_id" not in cols:
            return empty_report

        rows = conn.execute(
            """
            SELECT id, dispatch_time, agent_name, task_type, tokens_used, status,
                   summary_excerpt, note, skill_used, session_id
            FROM subagent_dispatches
            WHERE dispatch_time >= ? AND TRIM(COALESCE(session_id, '')) != ''
            ORDER BY id ASC
            """,
            (from_date,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return empty_report

    by_session: Dict[str, List[sqlite3.Row]] = {}
    total_audits = 0
    for row in rows:
        sid = str(row["session_id"]).strip()
        by_session.setdefault(sid, []).append(row)
        if (
            str(row["agent_name"] or "").strip().lower() == "ada"
            and str(row["task_type"] or "").strip().lower() == "audit"
            and row["status"] == "accepted"
        ):
            total_audits += 1

    groups: Dict[str, Dict[str, Any]] = {}
    total_dispatches = 0
    for s_rows in by_session.values():
        for idx, work in enumerate(s_rows):
            if str(work["agent_name"] or "").strip().lower() == "ada":
                continue
            total_dispatches += 1
            skill = str(work["skill_used"] or "").strip() or "none"
            bucket = groups.setdefault(
                skill,
                {"N": 0, "accepted": 0, "rejected": 0, "pass_count": 0, "fail_count": 0, "no_audit": 0, "tokens": []},
            )
            bucket["N"] += 1
            if work["status"] == "accepted":
                bucket["accepted"] += 1
            elif work["status"] == "rejected":
                bucket["rejected"] += 1

            verdict = _extract_audit_verdict(_find_matching_audit(s_rows, idx))
            if verdict == "pass":
                bucket["pass_count"] += 1
            elif verdict == "fail":
                bucket["fail_count"] += 1
            else:
                bucket["no_audit"] += 1

            if work["tokens_used"] is not None:
                bucket["tokens"].append(int(work["tokens_used"]))

    if total_dispatches == 0:
        return {
            "from_date": from_date,
            "db_path": str(resolved_db),
            "total_dispatches": 0,
            "total_audits": total_audits,
            "skills": [],
        }

    raw_entries: List[Dict[str, Any]] = []
    none_pass_rate: Optional[float] = None
    for skill, bucket in groups.items():
        n = bucket["N"]
        audited = bucket["pass_count"] + bucket["fail_count"]
        pass_rate = round(100.0 * bucket["pass_count"] / audited, 1) if audited > 0 else None
        tokens = bucket["tokens"]
        avg_tokens = round(statistics.mean(tokens), 1) if tokens else None
        median_tokens = round(statistics.median(tokens), 1) if tokens else None
        if skill == "none":
            none_pass_rate = pass_rate
        raw_entries.append(
            {
                "skill_used": skill,
                "N": n,
                "accepted": bucket["accepted"],
                "rejected": bucket["rejected"],
                "pass_count": bucket["pass_count"],
                "fail_count": bucket["fail_count"],
                "no_audit": bucket["no_audit"],
                "pass_rate": pass_rate,
                "avg_tokens": avg_tokens,
                "median_tokens": median_tokens,
                "tokens_coverage": f"{len(tokens)}/{n}",
            }
        )

    for entry in raw_entries:
        entry["status"] = _skill_promotion_status(
            entry["skill_used"], entry["N"], entry["pass_rate"], none_pass_rate
        )

    raw_entries.sort(key=lambda item: (item["skill_used"] != "none", -item["N"], item["skill_used"]))
    return {
        "from_date": from_date,
        "db_path": str(resolved_db),
        "total_dispatches": total_dispatches,
        "total_audits": total_audits,
        "skills": raw_entries,
    }


def format_skills_report_table(report: Dict[str, Any]) -> str:
    """Formatuje raport ewaluacji skilli jako zwięzłą tabelę tekstową."""
    if report.get("total_dispatches", 0) == 0 or not report.get("skills"):
        return f"Brak wywołań z session_id od {report.get('from_date', '')} (total_dispatches: 0)."

    lines = [
        f"Ewaluacja skilli od {report['from_date']} (wywołania: {report['total_dispatches']}, audyty Ady: {report['total_audits']})",
        f"{'skill_used':<28} {'N':>3} {'acc/rej':>7} {'PASS':>4} {'FAIL':>4} {'n/a':>4} {'%PASS':>7} {'avg_tok':>8} {'med_tok':>8} {'tok_cov':>7}  status",
        "-" * 112,
    ]
    for row in report["skills"]:
        acc_rej = f"{row['accepted']}/{row['rejected']}"
        pass_rate_s = f"{row['pass_rate']:.1f}%" if row["pass_rate"] is not None else "n/a"
        avg_s = f"{row['avg_tokens']:.1f}" if row["avg_tokens"] is not None else "n/a"
        med_s = f"{row['median_tokens']:.1f}" if row["median_tokens"] is not None else "n/a"
        lines.append(
            f"{row['skill_used']:<28} {row['N']:>3} {acc_rej:>7} {row['pass_count']:>4} {row['fail_count']:>4} "
            f"{row['no_audit']:>4} {pass_rate_s:>7} {avg_s:>8} {med_s:>8} {row['tokens_coverage']:>7}  {row['status']}"
        )
    return "\n".join(lines)


def list_skills_index(
    vault_root: Optional[Path] = None,
    role: str = "",
) -> List[Dict[str, str]]:
    """Zwraca lekki indeks skilli z półki (slug, role, description, path) do odkrywania w locie."""
    root = Path(vault_root).resolve() if vault_root else find_vault_root()
    config = ConfigManager(vault_root=root)
    shelf_skills = discover_skills(root, config=config)

    role_filter = normalize_nfc(str(role or "")).strip()
    role_keys = _resolve_role_keys(config, role_filter, role_filter) if role_filter else set()

    items: List[Dict[str, str]] = []
    for sm in shelf_skills:
        if not sm.has_skill_file or not sm.valid:
            continue
        if role_keys:
            skill_roles = {
                normalize_nfc(part).strip().lower()
                for part in str(sm.role or "").split(",")
                if part.strip()
            }
            if not (skill_roles & role_keys):
                continue
        items.append({
            "slug": sm.slug,
            "role": sm.role,
            "description": sm.description,
            "path": sm.path,
        })
    return items


def format_skills_index(items: List[Dict[str, str]]) -> str:
    """Formatuje indeks skilli jako zwięzłe wiersze `slug | description | path`."""
    if not items:
        return "Brak dostępnych skilli dla podanych kryteriów."
    return "\n".join(
        f"{item['slug']} | {item['description']} | {item['path']}"
        for item in items
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bramka destylatu SAT subagentów (Reguła 8, fail-closed).")
    parser.add_argument("--agent", help="Identyfikator roli (role_key) lub imię subagenta (np. researcher, Klara)")
    parser.add_argument("--task-type", help="Typ zadania (np. research, code, audit)")
    parser.add_argument("--file", help="Plik z destylatem (domyślnie stdin)")
    parser.add_argument("--tokens", type=int, default=None, help="Zużycie tokenów subagenta w jego piaskownicy")
    parser.add_argument("--transcript-path", default=None, help="transcript.jsonl sesji rodzica (domyślnie LAB_TRANSCRIPT_PATH lub przeszukanie brain/)")
    parser.add_argument("--subagent-id", default=None, help="Antigravity: conversation_id subagenta (nadawca wiadomości); Claude Code: tool_use_id wywołania Agent")
    parser.add_argument("--sha256", default=None, help="SHA-256 znormalizowanego destylatu (z --print-sha)")
    parser.add_argument("--print-sha", action="store_true", help="Wypisz SHA-256 destylatu i zakończ")
    parser.add_argument("--check-only", action="store_true", help="Lokalna walidacja formatu SAT i limitu tokenów bez transkryptu i zapisu do DB")
    parser.add_argument("--auto-bind", action="store_true", help="Automatycznie pobierz najnowszą wiadomość od --subagent-id z transkryptu, wylicz SHA-256 i zarejestruj")
    parser.add_argument("--skill", default="", help="Slug użytego skilla (lub 'none' gdy żaden nie był użyty)")
    parser.add_argument("--project", default=None, help="Ścieżka katalogu projektu (opcjonalnie do weryfikacji skills_map)")
    parser.add_argument("--eval-skills", action="store_true", help="Tryb raportowy read-only: ewaluacja skuteczności skilli wg session_id")
    parser.add_argument("--list-skills", action="store_true", help="Wypisz zwięzły indeks skilli (slug | description | path) do odczytu w locie")
    parser.add_argument("--role", default="", help="Opcjonalny filtr roli dla --list-skills (np. engineer, Maks, designer)")
    parser.add_argument("--from", dest="from_date", default="2026-12-01", help="Dolna granica daty dla --eval-skills (domyślnie 2026-12-01)")
    parser.add_argument("--json", action="store_true", help="Wypisz raport --eval-skills lub --list-skills w formacie JSON")
    parser.add_argument("--db-path", default=None, help="Ścieżka do bazy SQLite (domyślnie lab_master.db z ConfigManager)")
    args = parser.parse_args(argv)

    if args.eval_skills:
        report = evaluate_skills_report(db_path=args.db_path, from_date=args.from_date)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_skills_report_table(report))
        return 0

    if args.list_skills:
        items = list_skills_index(role=args.role)
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            print(format_skills_index(items))
        return 0

    if args.check_only:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        return run_check_only(text, task_type=args.task_type)

    if args.print_sha:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        print(distillate_sha256(text))
        return 0

    if not args.agent or not args.task_type:
        parser.error("--agent i --task-type są wymagane")
    t_path = Path(args.transcript_path) if args.transcript_path else None
    p_dir = Path(args.project) if args.project else None

    if args.auto_bind:
        if not args.subagent_id or not str(args.subagent_id).strip():
            parser.error("--auto-bind wymaga --subagent-id")
        return run_auto_bind(
            args.agent,
            args.task_type,
            args.subagent_id,
            tokens_used=args.tokens,
            transcript_path=t_path,
            skill_used=args.skill,
            project_dir=p_dir,
        )

    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    return run_gate(
        text, args.agent, args.task_type, args.tokens,
        transcript_path=t_path, subagent_id=args.subagent_id, content_sha256=args.sha256,
        skill_used=args.skill,
        project_dir=p_dir,
    )


if __name__ == "__main__":
    sys.exit(main())
