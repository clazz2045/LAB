#!/usr/bin/env python3
"""media_ingest.py - Przyrostowe kopiowanie, katalogowanie i deduplikacja starych nośników danych.

Standard inżynieryjny:
- 100% Python Standard Library (Zero-Pip).
- Pełna integracja z core_config.ConfigManager (brak hardkodowanych nazw pokoi LAB).
- Relacyjna baza SQLite (media_catalog.db) w trybie WAL w pokoju baz danych.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.dont_write_bytecode = True

_script_dir = Path(__file__).resolve().parent
for _candidate in [_script_dir, *_script_dir.parents]:
    if (_candidate / "core_config.py").is_file():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

from core_config import ConfigError, ConfigManager, find_vault_root
from lab_core.schema import get_master_db_connection, open_master_db_readonly

MEDIA_DB_FILENAME = "media_catalog.db"
JUNK_EXACT_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
JUNK_PATH_SEGMENTS = frozenset({".spotlight-v100", ".trashes"})
RSYNC_PARTIAL_RETURN_CODES = frozenset({23, 24})

MEDIA_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    ingested_at TEXT NOT NULL,
    source_path TEXT,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_device TEXT NOT NULL,
    source_rel_path TEXT NOT NULL,
    current_location TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    mtime REAL NOT NULL,
    ext TEXT NOT NULL,
    sha256 TEXT,
    is_junk INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    ingested_at TEXT NOT NULL,
    UNIQUE(source_device, source_rel_path)
);

CREATE INDEX IF NOT EXISTS idx_files_size_bytes ON files(size_bytes);
CREATE INDEX IF NOT EXISTS idx_files_sha256 ON files(sha256);
CREATE INDEX IF NOT EXISTS idx_files_device_status ON files(source_device, status);
"""


@dataclass
class IngestResult:
    """Wynik operacji przyrostowego kopiowania i indeksacji nośnika."""

    source: str
    staging_dir: Optional[Path]
    db_path: Path
    dry_run: bool = False
    files_scanned: int = 0
    files_inserted: int = 0
    files_updated: int = 0
    files_unchanged: int = 0
    junk_detected: int = 0
    hashes_computed: int = 0
    rsync_returncode: int = 0
    rsync_log_path: Optional[Path] = None
    warnings: List[str] = field(default_factory=list)


@dataclass
class QuarantineCandidate:
    """Pojedynczy kandydat do przeniesienia do kwarantanny."""

    file_id: int
    source_device: str
    source_rel_path: str
    current_location: Path
    target_location: Path
    size_bytes: int
    reason: str
    sha256: Optional[str] = None
    original_location: Optional[str] = None


@dataclass
class QuarantineResult:
    """Wynik operacji kwarantanny śmieci i duplikatów."""

    source: str
    applied: bool
    candidates: List[QuarantineCandidate] = field(default_factory=list)
    moved_count: int = 0
    skipped_missing: int = 0
    bytes_reclaimable: int = 0


@dataclass
class RefreshResult:
    """Wynik aktualizacji lokalizacji plików w katalogu docelowym."""

    target_path: Path
    files_scanned: int = 0
    locations_updated: int = 0
    locations_unchanged: int = 0
    unmatched: int = 0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_text(value: str) -> str:
    """Konwertuje napis (w tym ścieżki z surogatami surrogateescape) do poprawnego UTF-8."""
    return value.encode("utf-8", errors="replace").decode("utf-8")


def validate_source_name(source: str) -> str:
    """Waliduje nazwę nośnika pod kątem bezpieczeństwa ścieżek."""
    cleaned = source.strip()
    if not cleaned:
        raise ValueError("Nazwa nośnika (--source) nie może być pusta.")
    if cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError(f"Nieprawidłowa nazwa nośnika: '{source}'.")
    return cleaned


def safe_subpath(root: Path, child_name: str) -> Path:
    """Buduje ścieżkę podrzędną i weryfikuje, że nie ucieka poza katalog bazowy."""
    root_res = root.resolve()
    candidate = (root_res / child_name).resolve()
    if not candidate.is_relative_to(root_res) or candidate == root_res:
        raise ValueError(f"Ścieżka '{candidate}' wykracza poza katalog bazowy '{root_res}'.")
    return candidate


def resolve_media_db_path(
    vault_root: Optional[Path] = None,
    config_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Path:
    """Zwraca kanoniczną ścieżkę do media_catalog.db w pokoju baz danych przez ConfigManager."""
    if db_path is not None:
        return Path(db_path).resolve()

    resolved_vault = Path(vault_root).resolve() if vault_root else find_vault_root(_script_dir)
    cfg = ConfigManager(config_path=config_path, vault_root=resolved_vault)
    try:
        db_room = cfg.get_room_by_role("sqlite-relational")
    except ConfigError:
        db_room = cfg.get_room("07")
    return (resolved_vault / db_room.path / MEDIA_DB_FILENAME).resolve()


def init_media_db(db_path: Path) -> sqlite3.Connection:
    """Inicjalizuje lub otwiera media_catalog.db w trybie WAL z pełnym schematem."""
    conn = get_master_db_connection(db_path)
    conn.executescript(MEDIA_SCHEMA_SQL)
    conn.commit()
    return conn


def is_junk_file(path: Path) -> bool:
    """Rozpoznaje systemowe śmieci (macOS/Windows) po nazwie lub segmencie ścieżki."""
    name = path.name
    if name.lower() in JUNK_EXACT_NAMES or name.startswith("._"):
        return True
    return any(part.lower() in JUNK_PATH_SEGMENTS for part in path.parts)


def compute_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Oblicza skrót SHA-256 pliku strumieniowo (1 MiB bufory)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _iter_regular_files(root: Path, skip_dir_names: Optional[Set[str]] = None) -> List[Path]:
    """Zwraca listę zwykłych plików (z pominięciem symlinków i opcjonalnych katalogów)."""
    collected: List[Path] = []
    skip = skip_dir_names or set()
    root_res = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_res, followlinks=False):
        if skip:
            dirnames[:] = [d for d in dirnames if d not in skip]
        dir_p = Path(dirpath)
        for fname in filenames:
            fpath = dir_p / fname
            if fpath.is_symlink():
                continue
            if fpath.is_file():
                collected.append(fpath)
    collected.sort()
    return collected


def run_rsync_copy(
    src_dir: Path,
    dest_dir: Path,
    log_path: Path,
) -> Tuple[int, Optional[str]]:
    """Kopiuje zawartość src_dir do dest_dir przez rsync (flagi zgodne z macOS openrsync)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "rsync",
        "-a",
        "-v",
        "--progress",
        f"{src_dir.resolve()}/",
        f"{dest_dir.resolve()}/",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Nie znaleziono narzędzia 'rsync' w systemie.") from exc

    if proc.returncode == 0:
        return 0, None

    log_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_text = _sanitize_text((proc.stderr or "").strip())
    log_content = (
        f"[{_utc_now_iso()}] rsync exit={proc.returncode}\n"
        f"CMD: {_sanitize_text(' '.join(cmd))}\n"
        f"STDERR:\n{stderr_text}\n"
    )
    log_path.write_text(log_content, encoding="utf-8", errors="replace")

    if proc.returncode in RSYNC_PARTIAL_RETURN_CODES or any(dest_dir.iterdir()):
        warning = (
            f"rsync zakończył się kodem {proc.returncode} (częściowe błędy odczytu); "
            f"szczegóły w {log_path}."
        )
        return proc.returncode, warning

    raise RuntimeError(
        f"rsync nie powiódł się (kod {proc.returncode}). Szczegóły w {log_path}."
    )


def _compute_pending_hashes(
    conn: sqlite3.Connection,
    full_hash: bool,
    warnings: List[str],
) -> int:
    """Oblicza brakujące SHA-256 (dla wszystkich przy full_hash lub kolizji size_bytes > 0)."""
    if full_hash:
        rows = conn.execute(
            "SELECT id, current_location FROM files WHERE sha256 IS NULL ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, current_location
            FROM files
            WHERE sha256 IS NULL
              AND size_bytes > 0
              AND size_bytes IN (
                  SELECT size_bytes
                  FROM files
                  WHERE size_bytes > 0
                  GROUP BY size_bytes
                  HAVING COUNT(*) > 1
              )
            ORDER BY id
            """
        ).fetchall()

    computed = 0
    for row in rows:
        fpath = Path(row["current_location"])
        if not fpath.is_file():
            warnings.append(f"Pominięto brakujący plik przy hashowaniu: {fpath}")
            continue
        try:
            digest = compute_sha256(fpath)
        except OSError as exc:
            warnings.append(f"Błąd odczytu przy hashowaniu {fpath}: {exc}")
            continue
        conn.execute("UPDATE files SET sha256 = ? WHERE id = ?", (digest, row["id"]))
        computed += 1
    return computed


def ingest_media(
    source: str,
    src_dir: Optional[Path],
    staging_root: Optional[Path],
    db_path: Path,
    *,
    skip_copy: bool = False,
    index_only: bool = False,
    full_hash: bool = False,
    dry_run: bool = False,
    notes: str = "",
) -> IngestResult:
    """Wykonuje przyrostowy ingest nośnika do stagingu (lub bezpośredni --index-only) i katalogu SQLite."""
    clean_source = validate_source_name(source)
    if index_only and skip_copy:
        raise ValueError("Flagi --index-only i --skip-copy wykluczają się wzajemnie.")

    dest_dir: Optional[Path] = None
    log_path: Optional[Path] = None
    src_res: Optional[Path] = None

    if index_only:
        if src_dir is None:
            raise ValueError("Parametr --src jest wymagany dla trybu --index-only.")
        src_res = src_dir.resolve()
        if not src_res.is_dir():
            raise FileNotFoundError(f"Katalog źródłowy nie istnieje lub nie jest katalogiem: {src_res}")
        scan_root: Path = src_res
    else:
        if staging_root is None:
            raise ValueError("Parametr --staging-root jest wymagany, gdy nie użyto --index-only.")
        staging_root_res = staging_root.resolve()
        dest_dir = safe_subpath(staging_root_res, clean_source)
        log_path = staging_root_res / "_logs" / f"{clean_source}_rsync.log"

        if not skip_copy:
            if src_dir is None:
                raise ValueError("Parametr --src jest wymagany, gdy nie użyto --skip-copy.")
            src_res = src_dir.resolve()
            if not src_res.is_dir():
                raise FileNotFoundError(f"Katalog źródłowy nie istnieje lub nie jest katalogiem: {src_res}")
        else:
            if not dest_dir.is_dir():
                raise FileNotFoundError(f"Katalog staging dla --skip-copy nie istnieje: {dest_dir}")
        scan_root = dest_dir

    result = IngestResult(
        source=clean_source,
        staging_dir=dest_dir,
        db_path=db_path.resolve(),
        dry_run=dry_run,
    )

    if dry_run:
        dry_scan_root = src_res if (index_only or not skip_copy) else dest_dir
        assert dry_scan_root is not None
        files = _iter_regular_files(dry_scan_root)
        result.files_scanned = len(files)
        result.junk_detected = sum(1 for f in files if is_junk_file(f.relative_to(dry_scan_root)))
        return result

    if not index_only and not skip_copy and src_res is not None:
        assert dest_dir is not None and log_path is not None
        rc, warn = run_rsync_copy(src_res, dest_dir, log_path)
        result.rsync_returncode = rc
        if warn:
            result.rsync_log_path = log_path
            result.warnings.append(warn)

    scanned_files = _iter_regular_files(scan_root)
    result.files_scanned = len(scanned_files)
    now_iso = _utc_now_iso()

    conn = init_media_db(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO devices (name, ingested_at, source_path, notes)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    ingested_at = excluded.ingested_at,
                    source_path = COALESCE(excluded.source_path, devices.source_path),
                    notes = CASE
                        WHEN excluded.notes != '' THEN excluded.notes
                        ELSE devices.notes
                    END
                """,
                (_sanitize_text(clean_source), now_iso, _sanitize_text(str(src_res)) if src_res else None, _sanitize_text(notes)),
            )

            existing_rows = conn.execute(
                """
                SELECT id, source_rel_path, current_location, size_bytes, mtime, is_junk
                FROM files
                WHERE source_device = ?
                """,
                (clean_source,),
            ).fetchall()
            existing_map: Dict[str, sqlite3.Row] = {
                row["source_rel_path"]: row for row in existing_rows
            }

            for fpath in scanned_files:
                rel_path = fpath.relative_to(scan_root)
                rel_posix = _sanitize_text(rel_path.as_posix())
                stat = fpath.stat()
                size_bytes = int(stat.st_size)
                mtime = float(stat.st_mtime)
                ext = _sanitize_text(fpath.suffix.lower())
                junk_flag = 1 if is_junk_file(rel_path) else 0
                if junk_flag:
                    result.junk_detected += 1
                loc_str = _sanitize_text(str(fpath.resolve()))

                prev = existing_map.get(rel_posix)
                if prev is not None:
                    same_meta = (
                        prev["size_bytes"] == size_bytes
                        and abs(float(prev["mtime"]) - mtime) < 1e-6
                        and prev["is_junk"] == junk_flag
                    )
                    if same_meta:
                        if prev["current_location"] != loc_str:
                            conn.execute(
                                "UPDATE files SET current_location = ? WHERE id = ?",
                                (loc_str, prev["id"]),
                            )
                            result.files_updated += 1
                        else:
                            result.files_unchanged += 1
                        continue

                    conn.execute(
                        """
                        UPDATE files
                        SET current_location = ?,
                            size_bytes = ?,
                            mtime = ?,
                            ext = ?,
                            sha256 = NULL,
                            is_junk = ?,
                            status = 'active',
                            ingested_at = ?
                        WHERE id = ?
                        """,
                        (loc_str, size_bytes, mtime, ext, junk_flag, now_iso, prev["id"]),
                    )
                    result.files_updated += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO files (
                            source_device, source_rel_path, current_location,
                            size_bytes, mtime, ext, sha256, is_junk, status, ingested_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 'active', ?)
                        """,
                        (
                            clean_source,
                            rel_posix,
                            loc_str,
                            size_bytes,
                            mtime,
                            ext,
                            junk_flag,
                            now_iso,
                        ),
                    )
                    result.files_inserted += 1

            result.hashes_computed = _compute_pending_hashes(conn, full_hash, result.warnings)
    finally:
        conn.close()

    return result


def generate_report(
    db_path: Path,
    source: Optional[str] = None,
    out_path: Optional[Path] = None,
) -> str:
    """Generuje zwięzły raport Markdown o katalogu nośników, duplikatach i śmieciach."""
    conn = open_master_db_readonly(db_path)
    try:
        clean_source = validate_source_name(source) if source else None
        where_clause = "WHERE source_device = ?" if clean_source else ""
        params: Tuple[Any, ...] = (clean_source,) if clean_source else ()

        devices_count = conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
        stats = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_files,
                COALESCE(SUM(size_bytes), 0) AS total_bytes,
                COALESCE(SUM(CASE WHEN sha256 IS NOT NULL THEN 1 ELSE 0 END), 0) AS hashed_files,
                COALESCE(SUM(CASE WHEN is_junk = 1 THEN 1 ELSE 0 END), 0) AS junk_files,
                COALESCE(SUM(CASE WHEN is_junk = 1 THEN size_bytes ELSE 0 END), 0) AS junk_bytes,
                COALESCE(SUM(CASE WHEN status = 'quarantined' THEN 1 ELSE 0 END), 0) AS quarantined_files
            FROM files
            {where_clause}
            """,
            params,
        ).fetchone()

        dup_groups_all = conn.execute(
            """
            SELECT sha256, COUNT(*) AS cnt, MAX(size_bytes) AS size_bytes
            FROM files
            WHERE sha256 IS NOT NULL AND is_junk = 0 AND status = 'active'
            GROUP BY sha256
            HAVING COUNT(*) > 1
            ORDER BY (COUNT(*) - 1) * MAX(size_bytes) DESC
            """
        ).fetchall()

        cross_device_groups: List[sqlite3.Row] = []
        for grp in dup_groups_all:
            members = conn.execute(
                """
                SELECT source_device, source_rel_path, current_location, size_bytes
                FROM files
                WHERE sha256 = ? AND is_junk = 0 AND status = 'active'
                ORDER BY mtime ASC, id ASC
                """,
                (grp["sha256"],),
            ).fetchall()
            devices_in_grp = {m["source_device"] for m in members}
            if clean_source and clean_source not in devices_in_grp:
                continue
            if len(devices_in_grp) > 1 or not clean_source:
                cross_device_groups.append(grp)

        total_redundant = sum(g["cnt"] - 1 for g in cross_device_groups)
        reclaimable_bytes = sum((g["cnt"] - 1) * g["size_bytes"] for g in cross_device_groups)

        lines: List[str] = [
            f"# Raport Katalogu Nośników ({clean_source or 'Wszystkie nośniki'})",
            "",
            f"- Wygenerowano: `{_utc_now_iso()}`",
            f"- Baza danych: `{db_path.resolve()}`",
            f"- Zarejestrowane nośniki: **{devices_count}**",
            f"- Pliki łącznie: **{stats['total_files']}** ({stats['total_bytes']} B)",
            f"- Pliki z policzonym SHA-256: **{stats['hashed_files']}**",
            f"- Śmieci systemowe (`is_junk=1`): **{stats['junk_files']}** ({stats['junk_bytes']} B)",
            f"- Pliki w kwarantannie: **{stats['quarantined_files']}**",
            f"- Grupy duplikatów SHA-256 (aktywne, nie-śmieci): **{len(cross_device_groups)}** "
            f"(nadmiarowych kopii: **{total_redundant}**, do odzyskania: **{reclaimable_bytes} B**)",
            "",
        ]

        if cross_device_groups:
            lines.append("## Przykładowe duplikaty")
            lines.append("")
            for grp in cross_device_groups[:10]:
                lines.append(
                    f"- `sha256:{grp['sha256'][:12]}...` | kopii: {grp['cnt']} | rozmiar: {grp['size_bytes']} B"
                )
                members = conn.execute(
                    """
                    SELECT source_device, source_rel_path
                    FROM files
                    WHERE sha256 = ? AND is_junk = 0 AND status = 'active'
                    ORDER BY mtime ASC, id ASC
                    LIMIT 5
                    """,
                    (grp["sha256"],),
                ).fetchall()
                for m in members:
                    lines.append(f"  - `{m['source_device']}`: `{m['source_rel_path']}`")
            lines.append("")

        junk_samples = conn.execute(
            f"""
            SELECT source_device, source_rel_path, size_bytes
            FROM files
            {where_clause + ' AND is_junk = 1' if where_clause else 'WHERE is_junk = 1'}
            ORDER BY id ASC
            LIMIT 10
            """,
            params,
        ).fetchall()
        if junk_samples:
            lines.append("## Przykładowe śmieci systemowe")
            lines.append("")
            for js in junk_samples:
                lines.append(
                    f"- `{js['source_device']}`: `{js['source_rel_path']}` ({js['size_bytes']} B)"
                )
            lines.append("")

        report_text = "\n".join(lines)
    finally:
        conn.close()

    if out_path is not None:
        out_res = out_path.resolve()
        out_res.parent.mkdir(parents=True, exist_ok=True)
        out_res.write_text(report_text, encoding="utf-8", errors="replace")

    return report_text


def _collect_quarantine_candidates(
    conn: sqlite3.Connection,
    source: str,
    staging_root: Path,
) -> List[QuarantineCandidate]:
    """Wyznacza pliki nośnika source kwalifikujące się do kwarantanny (śmieci + duplikaty)."""
    quarantine_base = safe_subpath(staging_root, "_duplicates")
    device_quarantine_root = safe_subpath(quarantine_base, source)
    candidates: List[QuarantineCandidate] = []
    seen_ids: Set[int] = set()

    # 1. Śmieci systemowe na nośniku source
    junk_rows = conn.execute(
        """
        SELECT id, source_device, source_rel_path, current_location, size_bytes, sha256
        FROM files
        WHERE source_device = ? AND status = 'active' AND is_junk = 1
        ORDER BY id ASC
        """,
        (source,),
    ).fetchall()
    for row in junk_rows:
        seen_ids.add(row["id"])
        candidates.append(
            QuarantineCandidate(
                file_id=row["id"],
                source_device=row["source_device"],
                source_rel_path=row["source_rel_path"],
                current_location=Path(row["current_location"]),
                target_location=device_quarantine_root / row["source_rel_path"],
                size_bytes=int(row["size_bytes"]),
                reason="junk",
                sha256=row["sha256"],
            )
        )

    # 2. Dokładne duplikaty SHA-256 (zachowujemy oryginał: z innego nośnika lub najstarszy na source)
    sha_rows = conn.execute(
        """
        SELECT DISTINCT sha256
        FROM files
        WHERE source_device = ? AND status = 'active' AND is_junk = 0 AND sha256 IS NOT NULL
        """,
        (source,),
    ).fetchall()

    for srow in sha_rows:
        digest = srow["sha256"]
        members = conn.execute(
            """
            SELECT id, source_device, source_rel_path, current_location, size_bytes, mtime
            FROM files
            WHERE sha256 = ? AND status = 'active' AND is_junk = 0
            ORDER BY mtime ASC, id ASC
            """,
            (digest,),
        ).fetchall()
        if len(members) <= 1:
            continue

        other_device_members = [m for m in members if m["source_device"] != source]
        if other_device_members:
            original = other_device_members[0]
            to_quarantine = [m for m in members if m["source_device"] == source]
        else:
            # Wszystkie kopie na tym samym nośniku: najstarszy (wg mtime, id) zostaje oryginałem
            original = members[0]
            to_quarantine = members[1:]

        for dup in to_quarantine:
            if dup["id"] in seen_ids:
                continue
            seen_ids.add(dup["id"])
            candidates.append(
                QuarantineCandidate(
                    file_id=dup["id"],
                    source_device=dup["source_device"],
                    source_rel_path=dup["source_rel_path"],
                    current_location=Path(dup["current_location"]),
                    target_location=device_quarantine_root / dup["source_rel_path"],
                    size_bytes=int(dup["size_bytes"]),
                    reason="duplicate",
                    sha256=digest,
                    original_location=original["current_location"],
                )
            )

    return candidates


def quarantine_media(
    source: str,
    staging_root: Path,
    db_path: Path,
    *,
    apply: bool = False,
) -> QuarantineResult:
    """Przenosi śmieci i duplikaty do _duplicates/<source>/ (z --apply) lub zwraca podgląd."""
    clean_source = validate_source_name(source)
    staging_res = staging_root.resolve()

    conn = init_media_db(db_path) if apply else open_master_db_readonly(db_path)
    try:
        candidates = _collect_quarantine_candidates(conn, clean_source, staging_res)
        result = QuarantineResult(
            source=clean_source,
            applied=apply,
            candidates=candidates,
            bytes_reclaimable=sum(c.size_bytes for c in candidates),
        )
        if not apply:
            return result

        with conn:
            for cand in candidates:
                src_path = cand.current_location
                if not src_path.is_file():
                    result.skipped_missing += 1
                    continue
                cand.target_location.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_path), str(cand.target_location))
                conn.execute(
                    """
                    UPDATE files
                    SET current_location = ?, status = 'quarantined'
                    WHERE id = ?
                    """,
                    (_sanitize_text(str(cand.target_location.resolve())), cand.file_id),
                )
                result.moved_count += 1
        return result
    finally:
        conn.close()


def refresh_target(target_path: Path, db_path: Path) -> RefreshResult:
    """Aktualizuje current_location w bazie dla przeniesionych plików pod target_path."""
    target_res = target_path.resolve()
    if not target_res.is_dir():
        raise FileNotFoundError(f"Katalog docelowy nie istnieje lub nie jest katalogiem: {target_res}")

    scanned = _iter_regular_files(target_res, skip_dir_names={"_duplicates", "_logs"})
    result = RefreshResult(target_path=target_res, files_scanned=len(scanned))

    conn = init_media_db(db_path)
    try:
        with conn:
            for fpath in scanned:
                stat = fpath.stat()
                size_bytes = int(stat.st_size)
                mtime = float(stat.st_mtime)
                filename = _sanitize_text(fpath.name)
                resolved_str = _sanitize_text(str(fpath.resolve()))

                # 1. Próba dopasowania po (size_bytes, mtime, filename)
                rows_by_size = conn.execute(
                    """
                    SELECT id, source_rel_path, current_location, mtime, sha256
                    FROM files
                    WHERE status = 'active' AND size_bytes = ?
                    ORDER BY id ASC
                    """,
                    (size_bytes,),
                ).fetchall()

                if not rows_by_size:
                    result.unmatched += 1
                    continue

                meta_matches = [
                    r
                    for r in rows_by_size
                    if Path(r["source_rel_path"]).name == filename
                    and abs(float(r["mtime"]) - mtime) < 1e-3
                ]

                matched_row: Optional[sqlite3.Row] = None
                if len(meta_matches) == 1:
                    matched_row = meta_matches[0]
                else:
                    # 2. Rozstrzygnięcie / dopasowanie po SHA-256
                    digest = compute_sha256(fpath)
                    sha_matches = [r for r in rows_by_size if r["sha256"] == digest]
                    if sha_matches:
                        missing_loc = [
                            r for r in sha_matches if not Path(r["current_location"]).exists()
                        ]
                        matched_row = missing_loc[0] if missing_loc else sha_matches[0]

                if matched_row is None:
                    result.unmatched += 1
                    continue

                if matched_row["current_location"] != resolved_str:
                    conn.execute(
                        "UPDATE files SET current_location = ? WHERE id = ?",
                        (resolved_str, matched_row["id"]),
                    )
                    result.locations_updated += 1
                else:
                    result.locations_unchanged += 1
    finally:
        conn.close()

    return result


def build_parser() -> argparse.ArgumentParser:
    """Buduje parser CLI dla narzędzia media_ingest."""
    parser = argparse.ArgumentParser(
        prog="media_ingest.py",
        description="Przyrostowe kopiowanie, katalogowanie i deduplikacja nośników danych LAB.",
    )
    parser.add_argument("--vault-root", type=Path, default=None, help="Opcjonalna ścieżka skarbca LAB.")
    parser.add_argument("--db-path", type=Path, default=None, help="Opcjonalna ścieżka do media_catalog.db.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="Kopiowanie i przyrostowa indeksacja nośnika.")
    p_ingest.add_argument("--source", required=True, help="Unikalna nazwa nośnika.")
    p_ingest.add_argument("--src", type=Path, default=None, help="Katalog źródłowy nośnika.")
    p_ingest.add_argument("--staging-root", type=Path, default=None, help="Katalog stagingu (wymagane bez --index-only).")
    p_ingest.add_argument("--skip-copy", action="store_true", help="Pomiń rsync i indeksuj istniejący staging.")
    p_ingest.add_argument("--index-only", action="store_true", help="Indeksuj bezpośrednio źródło (Read-Only) bez kopiowania do stagingu.")
    p_ingest.add_argument("--full-hash", action="store_true", help="Licz SHA-256 dla wszystkich plików.")
    p_ingest.add_argument("--dry-run", action="store_true", help="Podgląd bez zapisu na dysk i do bazy.")

    p_report = sub.add_parser("report", help="Raport statystyk, duplikatów i śmieci.")
    p_report.add_argument("--source", default=None, help="Opcjonalne filtrowanie do jednego nośnika.")
    p_report.add_argument("--out", type=Path, default=None, help="Opcjonalna ścieżka wyjściowa .md.")

    p_quar = sub.add_parser("quarantine", help="Przenoszenie śmieci i duplikatów do _duplicates.")
    p_quar.add_argument("--source", required=True, help="Nazwa nośnika.")
    p_quar.add_argument("--staging-root", type=Path, required=True, help="Katalog stagingu.")
    p_quar.add_argument("--apply", action="store_true", help="Wykonaj przeniesienie (domyślnie dry-run).")

    p_ref = sub.add_parser("refresh-target", help="Aktualizuj current_location po przeniesieniu plików.")
    p_ref.add_argument("--path", type=Path, required=True, help="Katalog docelowy do przeskanowania.")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punkt wejścia CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = resolve_media_db_path(vault_root=args.vault_root, db_path=args.db_path)

    try:
        if args.command == "ingest":
            res = ingest_media(
                source=args.source,
                src_dir=args.src,
                staging_root=args.staging_root,
                db_path=db_path,
                skip_copy=args.skip_copy,
                index_only=args.index_only,
                full_hash=args.full_hash,
                dry_run=args.dry_run,
            )
            mode = "DRY-RUN" if res.dry_run else "OK"
            print(
                f"[{mode}] source={res.source} scanned={res.files_scanned} "
                f"inserted={res.files_inserted} updated={res.files_updated} "
                f"unchanged={res.files_unchanged} junk={res.junk_detected} "
                f"hashed={res.hashes_computed}"
            )
            for warn in res.warnings:
                print(f"WARN: {warn}", file=sys.stderr)
            return 0

        if args.command == "report":
            text = generate_report(db_path=db_path, source=args.source, out_path=args.out)
            if args.out is not None:
                print(f"Raport zapisany: {args.out.resolve()}")
            else:
                print(text)
            return 0

        if args.command == "quarantine":
            res = quarantine_media(
                source=args.source,
                staging_root=args.staging_root,
                db_path=db_path,
                apply=args.apply,
            )
            mode = "APPLIED" if res.applied else "DRY-RUN"
            print(
                f"[{mode}] source={res.source} candidates={len(res.candidates)} "
                f"moved={res.moved_count} skipped_missing={res.skipped_missing} "
                f"reclaimable_bytes={res.bytes_reclaimable}"
            )
            if not res.applied:
                for cand in res.candidates[:20]:
                    print(f"  - [{cand.reason}] {cand.source_rel_path} -> {cand.target_location}")
            return 0

        if args.command == "refresh-target":
            res = refresh_target(target_path=args.path, db_path=db_path)
            print(
                f"[OK] scanned={res.files_scanned} updated={res.locations_updated} "
                f"unchanged={res.locations_unchanged} unmatched={res.unmatched}"
            )
            return 0
    except (FileNotFoundError, ValueError, RuntimeError, ConfigError) as exc:
        print(f"BŁĄD: {_sanitize_text(str(exc))}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
