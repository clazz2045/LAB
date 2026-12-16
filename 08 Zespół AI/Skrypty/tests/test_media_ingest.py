#!/usr/bin/env python3
"""Testy jednostkowe dla media_ingest.py (100% stdlib, izolowane w TemporaryDirectory)."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

_TESTS_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _TESTS_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import media_ingest as mi


class TestMediaIngest(unittest.TestCase):
    """Zestaw testów pozytywnych, negatywnych i brzegowych dla media_ingest."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.staging_root = self.root / "Staging"
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "07 Bazy Danych" / "media_catalog.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_file(self, base: Path, rel: str, content: bytes, mtime: float | None = None) -> Path:
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        if mtime is not None:
            os.utime(target, (mtime, mtime))
        return target

    def test_resolve_media_db_path_uses_config_manager_custom_room(self) -> None:
        vault = self.root / "custom_vault"
        vault.mkdir()
        (vault / "07_Custom_SQL").mkdir()
        real_cfg = (_SCRIPTS_DIR.parent.parent / "lab.config.toml").read_text(encoding="utf-8")
        custom_cfg = real_cfg.replace('path = "07 Bazy Danych"', 'path = "07_Custom_SQL"')
        (vault / "lab.config.toml").write_text(custom_cfg, encoding="utf-8")
        resolved = mi.resolve_media_db_path(vault_root=vault)
        self.assertEqual(resolved, (vault / "07_Custom_SQL" / "media_catalog.db").resolve())

    def test_schema_wal_and_indexes(self) -> None:
        conn = mi.init_media_db(self.db_path)
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            self.assertIn("devices", tables)
            self.assertIn("files", tables)
            indexes = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertIn("idx_files_size_bytes", indexes)
            self.assertIn("idx_files_sha256", indexes)
        finally:
            conn.close()

    def test_incremental_ingest_two_devices_size_collision_and_real_duplicate(self) -> None:
        disk_a = self.root / "src_disk_a"
        disk_b = self.root / "src_disk_b"

        self._write_file(disk_a, "docs/unique.txt", b"unique-content-12345")
        self._write_file(disk_a, "docs/empty.txt", b"")
        self._write_file(disk_a, "photos/collision.bin", b"AAAAAAAAAA")  # 10 B
        self._write_file(disk_a, "photos/dup.bin", b"DUPLICATE_DATA_16")  # 17 B

        res_a = mi.ingest_media("disk_a", disk_a, self.staging_root, self.db_path)
        self.assertEqual(res_a.files_scanned, 4)
        self.assertEqual(res_a.files_inserted, 4)
        self.assertEqual(res_a.hashes_computed, 0)  # Brak kolizji rozmiarów w samym disk_a

        # Ponowny ingest disk_a bez zmian: przyrostowo zero duplikatów
        res_a2 = mi.ingest_media("disk_a", disk_a, self.staging_root, self.db_path)
        self.assertEqual(res_a2.files_inserted, 0)
        self.assertEqual(res_a2.files_unchanged, 4)

        # Drugi nośnik: kolizja rozmiaru (10 B, inna treść) + prawdziwy duplikat (17 B) + drugi pusty
        self._write_file(disk_b, "other/collision_diff.bin", b"BBBBBBBBBB")  # 10 B
        self._write_file(disk_b, "backup/dup_copy.bin", b"DUPLICATE_DATA_16")  # 17 B
        self._write_file(disk_b, "other/empty2.txt", b"")

        res_b = mi.ingest_media("disk_b", disk_b, self.staging_root, self.db_path)
        self.assertEqual(res_b.files_inserted, 3)
        # 2 pliki 10 B (disk_a + disk_b) + 2 pliki 17 B (disk_a + disk_b) = 4 hashe; puste pominięte!
        self.assertEqual(res_b.hashes_computed, 4)

        conn = mi.open_master_db_readonly(self.db_path)
        try:
            rows = {
                (r["source_device"], r["source_rel_path"]): r["sha256"]
                for r in conn.execute("SELECT source_device, source_rel_path, sha256 FROM files").fetchall()
            }
            self.assertIsNone(rows[("disk_a", "docs/unique.txt")])
            self.assertIsNone(rows[("disk_a", "docs/empty.txt")])
            self.assertIsNone(rows[("disk_b", "other/empty2.txt")])
            self.assertIsNotNone(rows[("disk_a", "photos/collision.bin")])
            self.assertIsNotNone(rows[("disk_b", "other/collision_diff.bin")])
            self.assertNotEqual(
                rows[("disk_a", "photos/collision.bin")],
                rows[("disk_b", "other/collision_diff.bin")],
            )
            self.assertEqual(
                rows[("disk_a", "photos/dup.bin")],
                rows[("disk_b", "backup/dup_copy.bin")],
            )
        finally:
            conn.close()

    def test_full_hash_and_dry_run(self) -> None:
        disk_c = self.root / "src_disk_c"
        self._write_file(disk_c, "one.txt", b"only-one")
        self._write_file(disk_c, "zero.txt", b"")

        dry = mi.ingest_media("disk_c", disk_c, self.staging_root, self.db_path, dry_run=True)
        self.assertTrue(dry.dry_run)
        self.assertEqual(dry.files_scanned, 2)
        self.assertFalse((self.staging_root / "disk_c").exists())
        self.assertFalse(self.db_path.exists())

        full = mi.ingest_media("disk_c", disk_c, self.staging_root, self.db_path, full_hash=True)
        self.assertEqual(full.hashes_computed, 2)

    def test_junk_detection_and_quarantine_dry_run_vs_apply(self) -> None:
        disk_a = self.root / "src_a"
        disk_b = self.root / "src_b"

        self._write_file(disk_a, "keep/photo.jpg", b"IMG_DATA_UNIQUE_SIZE", mtime=1700000000.0)
        self._write_file(disk_b, "copy/photo.jpg", b"IMG_DATA_UNIQUE_SIZE", mtime=1700000500.0)
        self._write_file(disk_b, "copy/photo_same_disk.jpg", b"IMG_DATA_UNIQUE_SIZE", mtime=1700000600.0)
        self._write_file(disk_b, ".DS_Store", b"junk1")
        self._write_file(disk_b, "copy/._photo.jpg", b"junk2")
        self._write_file(disk_b, "Thumbs.db", b"junk3")
        self._write_file(disk_b, "desktop.ini", b"junk4")
        self._write_file(disk_b, ".Spotlight-V100/Store-V2/data.db", b"junk5")
        self._write_file(disk_b, ".Trashes/501/deleted.txt", b"junk6")

        mi.ingest_media("disk_a", disk_a, self.staging_root, self.db_path)
        mi.ingest_media("disk_b", disk_b, self.staging_root, self.db_path)

        # Dry-run nie przenosi plików
        q_dry = mi.quarantine_media("disk_b", self.staging_root, self.db_path, apply=False)
        self.assertFalse(q_dry.applied)
        self.assertEqual(len(q_dry.candidates), 8)  # 6 śmieci + 2 duplikaty (bo oryginał na disk_a)
        self.assertTrue((self.staging_root / "disk_b" / ".DS_Store").is_file())

        # Apply przenosi do _duplicates/disk_b/ i nigdy nie usuwa
        q_app = mi.quarantine_media("disk_b", self.staging_root, self.db_path, apply=True)
        self.assertTrue(q_app.applied)
        self.assertEqual(q_app.moved_count, 8)
        self.assertFalse((self.staging_root / "disk_b" / ".DS_Store").exists())
        self.assertTrue((self.staging_root / "_duplicates" / "disk_b" / ".DS_Store").is_file())
        self.assertTrue((self.staging_root / "_duplicates" / "disk_b" / "copy" / "photo.jpg").is_file())
        # Oryginał na disk_a pozostaje nienaruszony
        self.assertTrue((self.staging_root / "disk_a" / "keep" / "photo.jpg").is_file())

    def test_quarantine_same_device_keeps_oldest_mtime(self) -> None:
        disk_s = self.root / "src_same"
        self._write_file(disk_s, "newer.bin", b"SAME_CONTENT_123", mtime=1700001000.0)
        self._write_file(disk_s, "older.bin", b"SAME_CONTENT_123", mtime=1600000000.0)

        mi.ingest_media("disk_s", disk_s, self.staging_root, self.db_path)
        res = mi.quarantine_media("disk_s", self.staging_root, self.db_path, apply=True)
        self.assertEqual(res.moved_count, 1)
        self.assertTrue((self.staging_root / "disk_s" / "older.bin").is_file())
        self.assertFalse((self.staging_root / "disk_s" / "newer.bin").exists())
        self.assertTrue((self.staging_root / "_duplicates" / "disk_s" / "newer.bin").is_file())

    def test_report_and_refresh_target(self) -> None:
        disk_r = self.root / "src_r"
        self._write_file(disk_r, "a/doc.txt", b"HELLO_WORLD_1234", mtime=1700000000.0)
        self._write_file(disk_r, "b/doc_dup.txt", b"HELLO_WORLD_1234", mtime=1700000100.0)
        self._write_file(disk_r, ".DS_Store", b"ds")

        mi.ingest_media("disk_r", disk_r, self.staging_root, self.db_path)

        report_out = self.root / "report.md"
        text = mi.generate_report(self.db_path, out_path=report_out)
        self.assertTrue(report_out.is_file())
        self.assertIn("Grupy duplikatów SHA-256", text)
        self.assertIn("a/doc.txt", text)
        self.assertIn(".DS_Store", text)

        # Przenieś doc.txt do katalogu docelowego i zmień nazwę dla doc_dup.txt -> refresh-target
        final_dir = self.root / "Media_Final"
        final_dir.mkdir()
        moved_1 = final_dir / "doc.txt"
        (self.staging_root / "disk_r" / "a" / "doc.txt").rename(moved_1)
        os.utime(moved_1, (1700000000.0, 1700000000.0))

        moved_2 = final_dir / "renamed_dup.txt"
        (self.staging_root / "disk_r" / "b" / "doc_dup.txt").rename(moved_2)

        ref = mi.refresh_target(final_dir, self.db_path)
        self.assertEqual(ref.files_scanned, 2)
        self.assertEqual(ref.locations_updated, 2)

        conn = mi.open_master_db_readonly(self.db_path)
        try:
            locs = {
                r["source_rel_path"]: r["current_location"]
                for r in conn.execute("SELECT source_rel_path, current_location FROM files").fetchall()
            }
            self.assertEqual(locs["a/doc.txt"], str(moved_1.resolve()))
            self.assertEqual(locs["b/doc_dup.txt"], str(moved_2.resolve()))
        finally:
            conn.close()

    def test_negative_missing_source_and_path_traversal(self) -> None:
        missing = self.root / "does_not_exist"
        with self.assertRaises(FileNotFoundError):
            mi.ingest_media("disk_x", missing, self.staging_root, self.db_path)

        with self.assertRaises(FileNotFoundError):
            mi.ingest_media("disk_x", None, self.staging_root, self.db_path, skip_copy=True)

        with self.assertRaises(ValueError):
            mi.ingest_media("../escape", missing, self.staging_root, self.db_path)

        # Weryfikacja kodu wyjścia CLI dla brakującego katalogu
        exit_code = mi.main(
            [
                "--db-path",
                str(self.db_path),
                "ingest",
                "--source",
                "disk_err",
                "--src",
                str(missing),
                "--staging-root",
                str(self.staging_root),
            ]
        )
        self.assertEqual(exit_code, 1)

    def test_rsync_partial_error_continues_indexing(self) -> None:
        disk_p = self.root / "src_partial"
        self._write_file(disk_p, "good.txt", b"ok")
        dest_p = self.staging_root / "disk_p"
        self._write_file(dest_p, "good.txt", b"ok")

        fake_proc = unittest.mock.Mock(returncode=23, stderr="rsync: read error on bad.bin")
        with patch("media_ingest.subprocess.run", return_value=fake_proc):
            res = mi.ingest_media("disk_p", disk_p, self.staging_root, self.db_path)

        self.assertEqual(res.rsync_returncode, 23)
        self.assertEqual(res.files_inserted, 1)
        self.assertIsNotNone(res.rsync_log_path)
        self.assertTrue(res.rsync_log_path.is_file())

    def test_rsync_non_utf8_output_0xcc_does_not_crash(self) -> None:
        tmp_bin = self.root / "bin"
        tmp_bin.mkdir()
        fake_rsync = tmp_bin / "rsync"
        fake_rsync.write_text(
            "#!/bin/sh\n"
            "printf 'copying file_\\314_test.jpg\\n'\n"
            "printf 'rsync: error on \\314_bad.jpg\\n' >&2\n"
            "exit 23\n",
            encoding="utf-8",
        )
        fake_rsync.chmod(0o755)

        src_dir = self.root / "usb_src"
        dest_dir = self.staging_root / "usb_disk"
        self._write_file(src_dir, "ok.jpg", b"123")
        self._write_file(dest_dir, "ok.jpg", b"123")
        log_path = self.staging_root / "_logs" / "usb_disk_rsync.log"

        old_path = os.environ.get("PATH", "")
        with patch.dict(os.environ, {"PATH": f"{tmp_bin}:{old_path}"}):
            rc, warn = mi.run_rsync_copy(src_dir, dest_dir, log_path)

        self.assertEqual(rc, 23)
        self.assertIsNotNone(warn)
        self.assertTrue(log_path.is_file())
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("rsync: error on", log_text)
        self.assertIn("\ufffd", log_text)

    def test_surrogate_path_sanitized_before_sqlite_insert(self) -> None:
        dest_dir = self.staging_root / "usb_surrogate"
        real_file = self._write_file(dest_dir, "normal.jpg", b"abc")
        real_stat = real_file.stat()

        surrogate_rel = Path("dir_\udccc/foto_\udccc.jp\udccc")
        fake_path = unittest.mock.MagicMock(spec=Path)
        fake_path.relative_to.return_value = surrogate_rel
        fake_path.stat.return_value = real_stat
        fake_path.suffix = ".jp\udccc"
        fake_path.resolve.return_value = dest_dir.resolve() / surrogate_rel

        with patch("media_ingest._iter_regular_files", return_value=[fake_path]):
            res = mi.ingest_media(
                "usb_surrogate",
                None,
                self.staging_root,
                self.db_path,
                skip_copy=True,
            )

        self.assertEqual(res.files_inserted, 1)
        conn = mi.open_master_db_readonly(self.db_path)
        try:
            row = conn.execute(
                "SELECT source_rel_path, current_location, ext FROM files WHERE source_device = ?",
                ("usb_surrogate",),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["source_rel_path"], "dir_?/foto_?.jp?")
            self.assertTrue(row["current_location"].endswith("dir_?/foto_?.jp?"))
            self.assertEqual(row["ext"], ".jp?")
        finally:
            conn.close()

    def test_index_only_scans_source_without_rsync_or_staging_root(self) -> None:
        disk_ro = self.root / "src_index_only"
        f_keep = self._write_file(disk_ro, "music/track1.mp3", b"AUDIO_DATA_001")
        f_dup = self._write_file(disk_ro, "music/track1_copy.mp3", b"AUDIO_DATA_001")
        self._write_file(disk_ro, ".DS_Store", b"junk")

        with patch("media_ingest.run_rsync_copy") as mock_rsync:
            exit_code = mi.main(
                [
                    "--db-path",
                    str(self.db_path),
                    "ingest",
                    "--source",
                    "gdrive_music",
                    "--src",
                    str(disk_ro),
                    "--index-only",
                ]
            )
            mock_rsync.assert_not_called()

        self.assertEqual(exit_code, 0)
        conn = mi.open_master_db_readonly(self.db_path)
        try:
            rows = {
                r["source_rel_path"]: r
                for r in conn.execute(
                    "SELECT source_rel_path, current_location, sha256, is_junk FROM files WHERE source_device = ?",
                    ("gdrive_music",),
                ).fetchall()
            }
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows["music/track1.mp3"]["current_location"], str(f_keep.resolve()))
            self.assertEqual(rows["music/track1_copy.mp3"]["current_location"], str(f_dup.resolve()))
            self.assertIsNotNone(rows["music/track1.mp3"]["sha256"])
            self.assertEqual(
                rows["music/track1.mp3"]["sha256"],
                rows["music/track1_copy.mp3"]["sha256"],
            )
            self.assertEqual(rows[".DS_Store"]["is_junk"], 1)
        finally:
            conn.close()

        # Ponowne uruchomienie --index-only jest przyrostowe (zero nowych wpisów)
        res_again = mi.ingest_media("gdrive_music", disk_ro, None, self.db_path, index_only=True)
        self.assertEqual(res_again.files_scanned, 3)
        self.assertEqual(res_again.files_inserted, 0)
        self.assertEqual(res_again.files_unchanged, 3)

        # Dry-run z index_only nie tworzy bazy
        dry_db = self.root / "dry_only.db"
        dry_res = mi.ingest_media(
            "gdrive_music", disk_ro, None, dry_db, index_only=True, dry_run=True
        )
        self.assertEqual(dry_res.files_scanned, 3)
        self.assertEqual(dry_res.junk_detected, 1)
        self.assertFalse(dry_db.exists())

    def test_negative_staging_root_required_without_index_only_and_invalid_index_only(self) -> None:
        disk_n = self.root / "src_neg"
        self._write_file(disk_n, "a.txt", b"abc")

        # Bez --index-only brak --staging-root kończy się błędem walidacji
        with self.assertRaises(ValueError):
            mi.ingest_media("disk_n", disk_n, None, self.db_path)

        exit_no_staging = mi.main(
            [
                "--db-path",
                str(self.db_path),
                "ingest",
                "--source",
                "disk_n",
                "--src",
                str(disk_n),
            ]
        )
        self.assertEqual(exit_no_staging, 1)

        # --index-only wymaga --src
        with self.assertRaises(ValueError):
            mi.ingest_media("disk_n", None, None, self.db_path, index_only=True)

        exit_no_src = mi.main(
            [
                "--db-path",
                str(self.db_path),
                "ingest",
                "--source",
                "disk_n",
                "--index-only",
            ]
        )
        self.assertEqual(exit_no_src, 1)

        # --index-only i --skip-copy wykluczają się wzajemnie
        with self.assertRaises(ValueError):
            mi.ingest_media(
                "disk_n", disk_n, self.staging_root, self.db_path, skip_copy=True, index_only=True
            )


if __name__ == "__main__":
    unittest.main()
