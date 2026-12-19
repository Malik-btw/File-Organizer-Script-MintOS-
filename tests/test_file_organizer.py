"""Zero-dependency unittest suite for file_organizer.py."""

from __future__ import annotations

import contextlib
import csv
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "file_organizer.py"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import file_organizer as fo  # noqa: E402


def _write_bytes(path: Path, data: bytes, *, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _write_text(path: Path, text: str, *, mtime: float | None = None) -> Path:
    return _write_bytes(path, text.encode("utf-8"), mtime=mtime)


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = fo.main(args)
    return code, stdout.getvalue(), stderr.getvalue()


def _read_jsonl(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    records: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _is_root_user() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


class BaseOrganizerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.root = self.base / "downloads"
        self.root.mkdir()
        self.history = self.base / "state" / "file-organizer" / "history.jsonl"
        self.config_dir = self.base / "config"
        self.config_dir.mkdir()
        self.env_patcher = mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(self.config_dir),
                "XDG_STATE_HOME": str(self.base / "state"),
            },
            clear=False,
        )
        self.env_patcher.start()
        os.environ.pop("XDG_DOWNLOAD_DIR", None)

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self._tmp.cleanup()

    def snapshot_tree(self, target: Path | None = None) -> dict[str, bytes | str]:
        base = target if target is not None else self.root
        snap: dict[str, bytes | str] = {}
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames.sort()
            filenames.sort()
            parent = Path(dirpath)
            rel_dir = parent.relative_to(base).as_posix()
            if rel_dir != ".":
                snap[rel_dir + "/"] = "DIR"
            for name in filenames:
                p = parent / name
                rel = p.relative_to(base).as_posix()
                if p.is_symlink():
                    snap[rel] = f"SYMLINK:{os.readlink(p)}"
                elif p.is_file():
                    snap[rel] = p.read_bytes()
                else:
                    snap[rel] = "OTHER"
        return snap


class TestPreviewAndBasicOrganize(BaseOrganizerTest):
    def test_default_preview_leaves_everything_untouched(self) -> None:
        _write_text(self.root / "report.pdf", "pdf")
        _write_text(self.root / "song.mp3", "mp3")
        _write_text(self.root / "existing_dir" / "nested.jpg", "jpg")
        before = self.snapshot_tree()

        code, out, err = _run_cli(["--folder", str(self.root), "--history-file", str(self.history)])

        self.assertEqual(code, 0, err)
        self.assertIn("PREVIEW", out)
        self.assertIn("Run with --apply to perform these moves.", out)
        self.assertEqual(self.snapshot_tree(), before)
        self.assertFalse(self.history.exists())

    def test_apply_dry_run_leaves_everything_untouched(self) -> None:
        _write_text(self.root / "notes.txt", "hello")
        before = self.snapshot_tree()

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--dry-run",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertIn("DRY RUN", out)
        self.assertEqual(self.snapshot_tree(), before)
        self.assertFalse(self.history.exists())

    def test_apply_moves_loose_files_and_keeps_existing_folders(self) -> None:
        _write_text(self.root / "invoice.pdf", "pdf-data")
        _write_text(self.root / "photo.png", "png-data")
        _write_text(self.root / "mystery.xyz123", "other-data")
        _write_text(self.root / "project" / "main.py", "print(1)")
        _write_text(self.root / "Documents" / "keep.txt", "existing")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertIn("Moved 3/3 files.", out)
        self.assertEqual((self.root / "Documents" / "invoice.pdf").read_text(), "pdf-data")
        self.assertEqual((self.root / "Images" / "photo.png").read_text(), "png-data")
        self.assertEqual((self.root / "Others" / "mystery.xyz123").read_text(), "other-data")
        self.assertEqual((self.root / "project" / "main.py").read_text(), "print(1)")
        self.assertEqual((self.root / "Documents" / "keep.txt").read_text(), "existing")
        self.assertFalse((self.root / "invoice.pdf").exists())

    def test_summary_only_suppresses_individual_lines(self) -> None:
        _write_text(self.root / "alpha.txt", "a")
        _write_text(self.root / ".hidden", "h")
        bad_cat = self.root / "Images"
        os.symlink(self.base / "nowhere", bad_cat)
        _write_text(self.root / "broken.jpg", "j")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--summary-only",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 1)
        self.assertNotIn("MOVED:", out)
        self.assertNotIn("alpha.txt' ->", out)
        self.assertNotIn("'.hidden': hidden entry", out)
        self.assertIn("1 loose files to organize", out)
        self.assertIn("Moved 1/1 files.", out)
        self.assertIn("Skipped 2 entries.", out)
        self.assertIn("ERROR:", err)
        self.assertIn("broken.jpg", err)

    def test_empty_directory_exits_cleanly(self) -> None:
        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertIn("0 loose files to organize", out)
        self.assertFalse(self.history.exists())


class TestExtensionsCollisionsAndNameMax(BaseOrganizerTest):
    def test_builtin_categories_and_extensions_invariants(self) -> None:
        self.assertEqual(len(fo.CATEGORIES), 11)
        all_exts = [ext for exts in fo.CATEGORIES.values() for ext in exts]
        self.assertEqual(len(all_exts), 102)
        self.assertEqual(len(all_exts), len(set(all_exts)))
        lengths = [len(ext) for ext, _ in fo.EXTENSIONS]
        self.assertEqual(lengths, sorted(lengths, reverse=True))

    def test_compound_extensions_route_before_shorter_suffixes(self) -> None:
        cases = {
            "backup.tar.gz": "Archives",
            "backup.tar.bz2": "Archives",
            "backup.tar.xz": "Archives",
            "backup.tar.zst": "Archives",
            "app.flatpakref": "Packages",
            "unknown.foobar": "Others",
            "noextension": "Others",
        }
        for filename, expected in cases.items():
            with self.subTest(filename=filename):
                self.assertEqual(fo.category_for(filename), expected)

    def test_case_preservation_on_collision_rename(self) -> None:
        _write_text(self.root / "Images" / "PHOTO.JPG", "old-img")
        _write_text(self.root / "PHOTO.JPG", "new-img")
        _write_text(self.root / "Archives" / "archive.TAR.GZ", "old-arc")
        _write_text(self.root / "archive.TAR.GZ", "new-arc")

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertEqual((self.root / "Images" / "PHOTO.JPG").read_text(), "old-img")
        self.assertEqual((self.root / "Images" / "PHOTO (2).JPG").read_text(), "new-img")
        self.assertEqual((self.root / "Archives" / "archive.TAR.GZ").read_text(), "old-arc")
        self.assertEqual((self.root / "Archives" / "archive (2).TAR.GZ").read_text(), "new-arc")

    def test_collision_numbering_skips_existing_and_reserved(self) -> None:
        dest_dir = self.root / "Documents"
        _write_text(dest_dir / "file.txt", "existing-1")
        _write_text(dest_dir / "file (2).txt", "existing-2")

        reserved = {
            dest_dir / "file.txt",
            dest_dir / "file (2).txt",
            dest_dir / "file (3).txt",
        }
        chosen = fo.unused_destination(dest_dir / "file.txt", reserved)
        self.assertEqual(chosen.name, "file (4).txt")

        # Verify dir_fd skips existing entries on disk plus reserved planned moves.
        dir_fd = os.open(dest_dir, fo.DIR_FLAGS)
        try:
            chosen_fd = fo.unused_destination(
                dest_dir / "file.txt",
                {"file (3).txt"},
                dir_fd=dir_fd,
            )
        finally:
            os.close(dir_fd)
        self.assertEqual(chosen_fd.name, "file (4).txt")

    def test_utf8_multibyte_truncation_respects_name_max(self) -> None:
        # Each emoji is 4 bytes in UTF-8; ".tar.gz" is 7 bytes; " (2)" is 4 bytes.
        stem = "\U0001f680" * 10  # 40 bytes
        suffix = ".tar.gz"
        name_max = 20

        result = fo._fit_filename(stem, suffix, 2, name_max)

        self.assertTrue(result.endswith(" (2).tar.gz"))
        encoded = result.encode("utf-8")
        self.assertLessEqual(len(encoded), name_max)
        # Budget = 20 - 7 - 4 = 9 bytes -> fits exactly 2 emojis (8 bytes), never splits 3rd.
        self.assertEqual(result, ("\U0001f680" * 2) + " (2).tar.gz")

    def test_extension_plus_tag_exceeding_name_max_raises_enametoolong(self) -> None:
        with self.assertRaises(OSError) as ctx:
            fo._fit_filename("file", ".tar.gz", 2, 10)  # " (2).tar.gz" is 11 bytes
        self.assertEqual(ctx.exception.errno, errno.ENAMETOOLONG)

        with self.assertRaises(OSError) as ctx2:
            fo._fit_filename("file", ".verylongext", None, 8)
        self.assertEqual(ctx2.exception.errno, errno.ENAMETOOLONG)

    def test_move_without_overwriting_retries_on_mid_apply_collision(self) -> None:
        src = _write_text(self.root / "doc.txt", "incoming")
        moves, _, errors = fo.plan_moves(self.root, fo.Config())
        self.assertEqual(errors, [])
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0].dest_name, "doc.txt")

        # Simulate destination appearing mid-apply (both planned name and "(2)").
        dest_dir = self.root / "Documents"
        _write_text(dest_dir / "doc.txt", "racer-1")
        _write_text(dest_dir / "doc (2).txt", "racer-2")

        real_link = os.link
        calls = 0

        def tracking_link(src_name, dst_name, **kwargs):
            nonlocal calls
            calls += 1
            return real_link(src_name, dst_name, **kwargs)

        with mock.patch("os.link", side_effect=tracking_link):
            dest_rel, created = fo.move_without_overwriting(moves[0], fo.Config(), 255)

        self.assertGreaterEqual(calls, 2)
        self.assertEqual(dest_rel, "Documents/doc (3).txt")
        self.assertEqual(created, [])
        self.assertFalse(src.exists())
        self.assertEqual((dest_dir / "doc.txt").read_text(), "racer-1")
        self.assertEqual((dest_dir / "doc (2).txt").read_text(), "racer-2")
        self.assertEqual((dest_dir / "doc (3).txt").read_text(), "incoming")


class TestSkipRulesAndSecurity(BaseOrganizerTest):
    def test_symlink_file_skipped_and_symlink_category_dir_fails(self) -> None:
        real_target = _write_text(self.base / "outside.txt", "keep")
        os.symlink(real_target, self.root / "link.txt")

        outside_dir = self.base / "outside_images"
        outside_dir.mkdir()
        os.symlink(outside_dir, self.root / "Images")
        pic = _write_text(self.root / "pic.png", "png")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 1)
        self.assertIn("symbolic link", out)
        self.assertTrue((self.root / "link.txt").is_symlink())
        self.assertTrue(pic.exists())
        self.assertEqual(list(outside_dir.iterdir()), [])
        self.assertIn("ERROR:", err)
        self.assertIn("pic.png", err)

    def test_hidden_dotfiles_skipped_in_organize(self) -> None:
        _write_text(self.root / ".env", "SECRET=1")
        _write_text(self.root / ".hidden.pdf", "hidden-pdf")
        _write_text(self.root / "visible.pdf", "visible-pdf")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / ".env").exists())
        self.assertTrue((self.root / ".hidden.pdf").exists())
        self.assertTrue((self.root / "Documents" / "visible.pdf").exists())
        self.assertIn("hidden entry", out)

    def test_all_unfinished_suffixes_skipped(self) -> None:
        expected = [
            ".part", ".partial", ".crdownload", ".download", ".tmp", ".temp",
            ".swp", ".swx", ".aria2", ".opdownload", ".!qb", ".!ut",
            ".filepart", ".lock", "~",
        ]
        for suffix in expected:
            self.assertIn(suffix, fo.UNFINISHED)

        mixed_case_samples = [
            "a.aria2",
            "b.opdownload",
            "c.!qB",
            "d.!ut",
            "e.filepart",
            "f.lock",
            "g.txt~",
            "h.CRDOWNLOAD",
            "i.part",
            "j.partial",
            "k.download",
            "l.tmp",
            "m.temp",
            "n.swp",
            "o.swx",
        ]
        for name in mixed_case_samples:
            _write_text(self.root / name, "partial")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertIn("0 loose files to organize", out)
        self.assertIn(f"Skipped {len(mixed_case_samples)} entries", out)
        for name in mixed_case_samples:
            self.assertTrue((self.root / name).exists(), name)

    def test_fifo_skipped_in_organize_and_does_not_block_duplicates(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("mkfifo not supported")
        fifo_path = self.root / "named.pipe"
        os.mkfifo(fifo_path)
        _write_text(self.root / "a.txt", "dup")
        _write_text(self.root / "b.txt", "dup")

        code_org, out_org, err_org = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_org, 0, err_org)
        self.assertTrue(fifo_path.exists())
        self.assertIn("not a regular file", out_org)

        # Restore into root for duplicate scan (same size/content as a second file).
        _write_text(self.root / "extra.txt", "dup")
        code_dup, out_dup, err_dup = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
        ])
        self.assertEqual(code_dup, 0, err_dup)
        data = json.loads(out_dup)
        self.assertTrue(any("named.pipe" in s for s in data["skipped"]))
        self.assertEqual(len(data["file_groups"]), 1)

    def test_script_skipped_by_inode_not_filename(self) -> None:
        real_script = self.base / "real_script.py"
        _write_text(real_script, "# actual script\n")
        fake_copy_1 = _write_text(self.root / "file_organizer.py", "# copy 1\n")
        fake_copy_2 = _write_text(self.root / "sub" / "file_organizer.py", "# copy 1\n")

        with mock.patch.object(fo, "SCRIPT_STAT", real_script.lstat()):
            self.assertEqual(
                fo.skip_reason("anything.py", "anything.py", real_script.lstat()),
                "organizer script",
            )
            self.assertIsNone(
                fo.skip_reason("file_organizer.py", "file_organizer.py", fake_copy_1.lstat())
            )

        # With the real SCRIPT_STAT, an unrelated copy named file_organizer.py is NOT skipped.
        self.assertIsNone(
            fo.skip_reason("file_organizer.py", "file_organizer.py", fake_copy_1.lstat())
        )
        code_dup, out_dup, err_dup = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
        ])
        self.assertEqual(code_dup, 0, err_dup)
        data = json.loads(out_dup)
        self.assertEqual(len(data["file_groups"]), 1)
        self.assertEqual(
            data["file_groups"][0]["paths"],
            ["file_organizer.py", "sub/file_organizer.py"],
        )

        # Organize should move the unrelated copy named file_organizer.py into Code/.
        code_org, _, err_org = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_org, 0, err_org)
        self.assertFalse(fake_copy_1.exists())
        self.assertTrue((self.root / "Code" / "file_organizer.py").exists())
        self.assertTrue(fake_copy_2.exists())

    def test_toctou_source_change_aborts_move(self) -> None:
        src = _write_text(self.root / "report.txt", "before")
        moves, _, errors = fo.plan_moves(self.root, fo.Config())
        self.assertEqual(errors, [])
        self.assertEqual(len(moves), 1)

        # Change source size/mtime after plan_moves().
        src.write_text("after-modified-longer", encoding="utf-8")

        with self.assertRaises(OSError) as ctx:
            fo.move_without_overwriting(moves[0], fo.Config(), 255)
        self.assertIn("source changed since the preview", str(ctx.exception))
        self.assertEqual(src.read_text(encoding="utf-8"), "after-modified-longer")
        self.assertFalse((self.root / "Documents" / "report.txt").exists())


class TestByDateBucketing(BaseOrganizerTest):
    def test_by_date_buckets_by_mtime(self) -> None:
        ts_jan = datetime(2024, 1, 15, 12, 0, 0).timestamp()
        ts_nov = datetime(2025, 11, 3, 9, 30, 0).timestamp()
        _write_text(self.root / "alpha.pdf", "jan-pdf", mtime=ts_jan)
        _write_text(self.root / "beta.jpg", "nov-jpg", mtime=ts_nov)

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--by-date",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 0, err)
        self.assertEqual((self.root / "Documents" / "2024" / "01" / "alpha.pdf").read_text(), "jan-pdf")
        self.assertEqual((self.root / "Images" / "2025" / "11" / "beta.jpg").read_text(), "nov-jpg")

    def test_by_date_rejects_symlink_at_year_or_month(self) -> None:
        ts_year = datetime(2023, 5, 10, 12, 0, 0).timestamp()
        ts_month = datetime(2024, 8, 20, 12, 0, 0).timestamp()
        year_target = self.base / "target_year"
        month_target = self.base / "target_month"
        year_target.mkdir()
        month_target.mkdir()

        (self.root / "Documents" / "2024").mkdir(parents=True)
        os.symlink(year_target, self.root / "Documents" / "2023")
        os.symlink(month_target, self.root / "Documents" / "2024" / "08")

        f_year = _write_text(self.root / "y.pdf", "year", mtime=ts_year)
        f_month = _write_text(self.root / "m.pdf", "month", mtime=ts_month)

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--by-date",
            "--history-file", str(self.history),
        ])

        self.assertEqual(code, 1)
        self.assertTrue(f_year.exists())
        self.assertTrue(f_month.exists())
        self.assertEqual(list(year_target.iterdir()), [])
        self.assertEqual(list(month_target.iterdir()), [])
        self.assertIn("y.pdf", err)
        self.assertIn("m.pdf", err)


class TestUndoJournal(BaseOrganizerTest):
    def test_apply_writes_history_with_private_permissions_and_zero_moves_writes_nothing(self) -> None:
        # 0 moves -> no history created
        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        self.assertFalse(self.history.exists())

        _write_text(self.root / "note.txt", "hello")
        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        self.assertTrue(self.history.exists())
        dir_mode = os.stat(self.history.parent).st_mode & 0o777
        file_mode = os.stat(self.history).st_mode & 0o777
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

        records = _read_jsonl(self.history)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["type"], "run")
        self.assertEqual(records[0]["root"], str(self.root))

    def test_undo_dry_run_makes_no_changes_or_tombstone(self) -> None:
        _write_text(self.root / "a.txt", "alpha")
        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        before_snap = self.snapshot_tree()
        before_records = _read_jsonl(self.history)

        code, out, err = _run_cli([
            "--undo",
            "--dry-run",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        self.assertIn("UNDO DRY RUN", out)
        self.assertIn("WOULD REVERT", out)
        self.assertEqual(self.snapshot_tree(), before_snap)
        self.assertEqual(_read_jsonl(self.history), before_records)

    def test_undo_restores_by_date_and_collision_renames_and_cleans_dirs(self) -> None:
        ts = datetime(2024, 6, 12, 12, 0, 0).timestamp()
        _write_text(self.root / "Images" / "2024" / "06" / "pic.png", "existing", mtime=ts)
        _write_text(self.root / "pic.png", "incoming-pic", mtime=ts)
        _write_text(self.root / "doc.pdf", "incoming-doc", mtime=ts)

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--by-date",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / "Images" / "2024" / "06" / "pic (2).png").exists())
        self.assertTrue((self.root / "Documents" / "2024" / "06" / "doc.pdf").exists())

        code, out, err = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)
        self.assertIn("Run marked undone.", out)
        self.assertEqual((self.root / "pic.png").read_text(), "incoming-pic")
        self.assertEqual((self.root / "doc.pdf").read_text(), "incoming-doc")
        self.assertEqual((self.root / "Images" / "2024" / "06" / "pic.png").read_text(), "existing")
        # Newly created Documents/2024/06 tree should be removed deepest-first.
        self.assertFalse((self.root / "Documents").exists())
        # Pre-existing Images/2024/06 must remain intact.
        self.assertTrue((self.root / "Images" / "2024" / "06").is_dir())

        # Second undo returns exit code 1.
        code2, _, err2 = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code2, 1)
        self.assertIn("No undoable run found", err2)

    def test_undo_partial_conflict_and_retry(self) -> None:
        _write_text(self.root / "a.txt", "orig-a")
        _write_text(self.root / "b.txt", "orig-b")

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)

        # Place a conflicting file at original source path of a.txt.
        _write_text(self.root / "a.txt", "blocker")

        code_partial, out_partial, err_partial = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_partial, 1)
        self.assertIn("remains active for retry", out_partial)
        self.assertIn("already exists", err_partial)
        self.assertEqual((self.root / "a.txt").read_text(), "blocker")
        self.assertEqual((self.root / "Documents" / "a.txt").read_text(), "orig-a")
        self.assertEqual((self.root / "b.txt").read_text(), "orig-b")

        types = [r["type"] for r in _read_jsonl(self.history)]
        self.assertIn("undo_partial", types)
        self.assertNotIn("undo", types)

        # Remove blocker and retry undo.
        (self.root / "a.txt").unlink()
        code_retry, out_retry, err_retry = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_retry, 0, err_retry)
        self.assertIn("Reverted 1/1 moves. Run marked undone.", out_retry)
        self.assertEqual((self.root / "a.txt").read_text(), "orig-a")
        self.assertFalse((self.root / "Documents").exists())

    def test_undo_refuses_modified_destination(self) -> None:
        _write_text(self.root / "report.txt", "original")
        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)

        dest = self.root / "Documents" / "report.txt"
        dest.write_text("edited-after-move", encoding="utf-8")

        code_undo, _, err_undo = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_undo, 1)
        self.assertIn("changed since it was moved", err_undo)
        self.assertFalse((self.root / "report.txt").exists())
        self.assertEqual(dest.read_text(), "edited-after-move")

    def test_undo_folder_scoping_and_latest_overall(self) -> None:
        other = self.base / "other_dir"
        other.mkdir()
        _write_text(self.root / "first.txt", "1")
        _write_text(other / "second.txt", "2")

        self.assertEqual(_run_cli([
            "--folder", str(self.root), "--apply", "--history-file", str(self.history)
        ])[0], 0)
        self.assertEqual(_run_cli([
            "--folder", str(other), "--apply", "--history-file", str(self.history)
        ])[0], 0)

        # Explicit --folder reverts only self.root even though other was newer.
        code, _, err = _run_cli([
            "--undo", "--folder", str(self.root), "--history-file", str(self.history)
        ])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / "first.txt").exists())
        self.assertTrue((other / "Documents" / "second.txt").exists())

        # Without --folder, reverts the remaining latest un-reverted run (other).
        code2, _, err2 = _run_cli([
            "--undo", "--history-file", str(self.history)
        ])
        self.assertEqual(code2, 0, err2)
        self.assertTrue((other / "second.txt").exists())

    def test_corrupt_history_line_warns_and_continues(self) -> None:
        _write_text(self.history, "{not valid json\n")
        _write_text(self.root / "ok.txt", "content")

        code, _, err = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code, 0, err)

        code_undo, out_undo, err_undo = _run_cli([
            "--undo",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_undo, 0)
        self.assertIn("WARNING: skipping corrupt history line 1", err_undo)
        self.assertIn("Run marked undone.", out_undo)
        self.assertTrue((self.root / "ok.txt").exists())


class TestConfigLoading(BaseOrganizerTest):
    def test_explicit_missing_and_invalid_json_exit_1(self) -> None:
        missing = self.base / "does_not_exist.json"
        code, _, err = _run_cli(["--folder", str(self.root), "--config", str(missing)])
        self.assertEqual(code, 1)
        self.assertIn("config file not found", err)

        invalid = _write_text(self.base / "bad.json", "{broken")
        code2, _, err2 = _run_cli(["--folder", str(self.root), "--config", str(invalid)])
        self.assertEqual(code2, 1)
        self.assertIn("invalid JSON", err2)

    def test_unknown_config_keys_rejected(self) -> None:
        cfg = _write_text(self.base / "unknown.json", json.dumps({"bogus_key": 123}))
        code, _, err = _run_cli(["--folder", str(self.root), "--config", str(cfg)])
        self.assertEqual(code, 1)
        self.assertIn("unknown config key", err)

    def test_unsafe_category_names_rejected(self) -> None:
        for bad_name in ("", ".", "..", ".hidden", "a/b", "bad\0name"):
            with self.subTest(bad_name=bad_name):
                cfg = _write_text(
                    self.base / "unsafe.json",
                    json.dumps({"categories": {bad_name: [".foo"]}}),
                )
                with self.assertRaises(ValueError):
                    fo.load_config(cfg, explicit=True)

    def test_extend_categories_true_merges_and_reassigns(self) -> None:
        cfg = _write_text(self.base / "extend.json", json.dumps({
            "extend_categories": True,
            "categories": {
                "Notes": [".md", ".note"],
            },
        }))
        loaded = fo.load_config(cfg, explicit=True)
        self.assertEqual(fo.category_for("readme.md", loaded.extensions), "Notes")
        self.assertEqual(fo.category_for("idea.note", loaded.extensions), "Notes")
        self.assertEqual(fo.category_for("report.pdf", loaded.extensions), "Documents")
        self.assertNotIn(".md", loaded.categories["Documents"])

    def test_extend_categories_false_replaces_builtins(self) -> None:
        cfg = _write_text(self.base / "replace.json", json.dumps({
            "extend_categories": False,
            "categories": {
                "OnlyCustom": [".custom"],
            },
        }))
        loaded = fo.load_config(cfg, explicit=True)
        self.assertEqual(list(loaded.categories.keys()), ["OnlyCustom"])
        self.assertEqual(fo.category_for("item.custom", loaded.extensions), "OnlyCustom")
        self.assertEqual(fo.category_for("report.pdf", loaded.extensions), "Others")

    def test_config_options_respected_and_xdg_default_loaded(self) -> None:
        ts = datetime(2024, 3, 7, 12, 0, 0).timestamp()
        default_dir = self.base / "custom_default"
        default_dir.mkdir()
        _write_text(default_dir / "keep.skipme", "skip", mtime=ts)
        _write_text(default_dir / "ignore.log", "ignored", mtime=ts)
        _write_text(default_dir / "move.pdf", "pdf-content", mtime=ts)
        _write_text(default_dir / "small1.txt", "12", mtime=ts)
        _write_text(default_dir / "small2.txt", "12", mtime=ts)
        _write_text(default_dir / "big1.txt", "0123456789", mtime=ts)
        _write_text(default_dir / "big2.txt", "0123456789", mtime=ts)

        xdg_cfg = self.config_dir / "file-organizer" / "config.json"
        _write_text(xdg_cfg, json.dumps({
            "unfinished_suffixes": [".skipme"],
            "exclude": ["*.log"],
            "default_folder": str(default_dir),
            "min_size": "5B",
            "by_date": True,
        }))

        # Duplicate scan uses default_folder, exclude, unfinished_suffixes, min_size from XDG config.
        code_dup, out_dup, err_dup = _run_cli(["--duplicates", "--format", "json"])
        self.assertEqual(code_dup, 0, err_dup)
        data = json.loads(out_dup)
        self.assertEqual(data["root"], str(default_dir))
        self.assertEqual(data["min_size"], 5)
        self.assertEqual(data["excluded_small"], 2)
        self.assertEqual(len(data["file_groups"]), 1)
        self.assertEqual(data["file_groups"][0]["paths"], ["big1.txt", "big2.txt"])

        # Organize uses default_folder, by_date, unfinished_suffixes, exclude from XDG config.
        code_org, _, err_org = _run_cli(["--apply", "--history-file", str(self.history)])
        self.assertEqual(code_org, 0, err_org)
        self.assertTrue((default_dir / "keep.skipme").exists())
        self.assertTrue((default_dir / "ignore.log").exists())
        self.assertTrue((default_dir / "Documents" / "2024" / "03" / "move.pdf").exists())


class TestXDGDownloadsResolution(BaseOrganizerTest):
    def test_env_var_takes_precedence_over_user_dirs(self) -> None:
        user_dirs = self.config_dir / "user-dirs.dirs"
        _write_text(user_dirs, 'XDG_DOWNLOAD_DIR="$HOME/FromFile"\n')
        with mock.patch.dict(os.environ, {"XDG_DOWNLOAD_DIR": str(self.base / "FromEnv")}):
            self.assertEqual(fo.resolve_default_downloads(), self.base / "FromEnv")

    def test_user_dirs_parsing_quotes_and_home_expansion_without_eval(self) -> None:
        home = str(Path.home())
        user_dirs = self.config_dir / "user-dirs.dirs"

        _write_text(user_dirs, '# comment\nXDG_DOWNLOAD_DIR="$HOME/MyDownloads"\n')
        self.assertEqual(fo.resolve_default_downloads(), Path(f"{home}/MyDownloads"))

        _write_text(user_dirs, 'XDG_DOWNLOAD_DIR="${HOME}/Other Downloads"\n')
        self.assertEqual(fo.resolve_default_downloads(), Path(f"{home}/Other Downloads"))

        # Must not execute shell expressions like $(...) and ignores relative paths.
        _write_text(user_dirs, 'XDG_DOWNLOAD_DIR="$(echo PWNED)"\n')
        self.assertEqual(fo.resolve_default_downloads(), Path.home() / "Downloads")

        # Relative paths in env var and user-dirs.dirs are ignored; last valid line wins.
        _write_text(
            user_dirs,
            'XDG_DOWNLOAD_DIR="$HOME/First"\n'
            'XDG_DOWNLOAD_DIR="relative/path"\n'
            'XDG_DOWNLOAD_DIR="$HOME/Last"\n',
        )
        with mock.patch.dict(os.environ, {"XDG_DOWNLOAD_DIR": "relative/env"}):
            self.assertEqual(fo.resolve_default_downloads(), Path(f"{home}/Last"))

        # Escaped quote/backslash inside double quotes.
        _write_text(user_dirs, 'XDG_DOWNLOAD_DIR="$HOME/a\\"b\\\\c"\n')
        self.assertEqual(fo.resolve_default_downloads(), Path(f'{home}/a"b\\c'))

    def test_fallback_to_home_downloads(self) -> None:
        self.assertEqual(fo.resolve_default_downloads(), Path.home() / "Downloads")


class TestDuplicateScanner(BaseOrganizerTest):
    def test_unique_size_files_are_not_hashed(self) -> None:
        _write_bytes(self.root / "a.bin", b"1")
        _write_bytes(self.root / "b.bin", b"22")
        _write_bytes(self.root / "c.bin", b"333")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["scanned_files"], 3)
        self.assertEqual(data["hashed_files"], 0)
        self.assertEqual(data["file_groups"], [])

    def test_partial_hash_distinguishes_middle_and_head_tail_without_false_results(self) -> None:
        head = b"H" * fo.PARTIAL_CHUNK
        tail = b"T" * fo.PARTIAL_CHUNK
        mid_a = b"A" * 4096
        mid_b = b"B" * 4096

        # Pair 1: same head & tail, different middle -> must NOT be reported as duplicates.
        _write_bytes(self.root / "mid_a.bin", head + mid_a + tail)
        _write_bytes(self.root / "mid_b.bin", head + mid_b + tail)

        # Pair 2: different head, same middle & tail -> partial hash must skip full hash.
        diff_head_dir = self.base / "diff_head"
        diff_head_dir.mkdir()
        _write_bytes(diff_head_dir / "h1.bin", (b"X" * fo.PARTIAL_CHUNK) + mid_a + tail)
        _write_bytes(diff_head_dir / "h2.bin", (b"Y" * fo.PARTIAL_CHUNK) + mid_a + tail)

        with mock.patch.object(fo, "_hash_full_file", wraps=fo._hash_full_file) as spy_full:
            code_dh, out_dh, err_dh = _run_cli([
                "--folder", str(diff_head_dir),
                "--duplicates",
                "--format", "json",
            ])
        self.assertEqual(code_dh, 0, err_dh)
        self.assertEqual(spy_full.call_count, 0)
        self.assertEqual(json.loads(out_dh)["file_groups"], [])

        # Pair 3: true duplicate > PARTIAL_THRESHOLD in self.root.
        _write_bytes(self.root / "dup_1.bin", (b"Q" * fo.PARTIAL_CHUNK) + mid_a + tail)
        _write_bytes(self.root / "dup_2.bin", (b"Q" * fo.PARTIAL_CHUNK) + mid_a + tail)

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(len(data["file_groups"]), 1)
        self.assertEqual(data["file_groups"][0]["paths"], ["dup_1.bin", "dup_2.bin"])

    def test_hardlink_aliases_ignored_and_counted(self) -> None:
        orig = _write_bytes(self.root / "orig.bin", b"shared-data")
        os.link(orig, self.root / "alias.bin")
        _write_bytes(self.root / "copy.bin", b"shared-data")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["aliases_ignored"], 1)
        self.assertEqual(len(data["file_groups"]), 1)
        group = data["file_groups"][0]
        self.assertEqual(group["count"], 2)
        self.assertEqual(group["reclaimable_bytes"], len(b"shared-data"))

    def test_parse_size_and_min_size_zero_vs_default(self) -> None:
        self.assertEqual(fo.parse_size(0), 0)
        self.assertEqual(fo.parse_size("0"), 0)
        self.assertEqual(fo.parse_size("10B"), 10)
        self.assertEqual(fo.parse_size("1K"), 1024)
        self.assertEqual(fo.parse_size("2KiB"), 2048)
        self.assertEqual(fo.parse_size("2KB"), 2000)
        self.assertEqual(fo.parse_size("1M"), 1024 ** 2)
        self.assertEqual(fo.parse_size("1MiB"), 1024 ** 2)
        self.assertEqual(fo.parse_size("1MB"), 1000 ** 2)
        self.assertEqual(fo.parse_size("1G"), 1024 ** 3)
        self.assertEqual(fo.parse_size("1GiB"), 1024 ** 3)
        self.assertEqual(fo.parse_size("1GB"), 1000 ** 3)
        self.assertEqual(fo.parse_size("1T"), 1024 ** 4)
        self.assertEqual(fo.parse_size("1TiB"), 1024 ** 4)
        self.assertEqual(fo.parse_size("1TB"), 1000 ** 4)
        self.assertEqual(fo.parse_size("1.5KB"), 1500)

        for bad in (True, False, -1, "-5", "10XB", "abc", "", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fo.parse_size(bad)  # type: ignore[arg-type]

        _write_bytes(self.root / "empty1", b"")
        _write_bytes(self.root / "empty2", b"")
        _write_bytes(self.root / "nonempty1", b"x")
        _write_bytes(self.root / "nonempty2", b"x")

        # Default min_size=1 excludes 0-byte files.
        code_def, out_def, err_def = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code_def, 0, err_def)
        d_def = json.loads(out_def)
        self.assertEqual(d_def["min_size"], 1)
        self.assertEqual(d_def["excluded_small"], 2)
        self.assertEqual(len(d_def["file_groups"]), 1)

        # --min-size 0 includes 0-byte files.
        code_zero, out_zero, err_zero = _run_cli([
            "--folder", str(self.root), "--duplicates", "--min-size", "0", "--format", "json"
        ])
        self.assertEqual(code_zero, 0, err_zero)
        d_zero = json.loads(out_zero)
        self.assertEqual(d_zero["min_size"], 0)
        self.assertEqual(d_zero["excluded_small"], 0)
        self.assertEqual(len(d_zero["file_groups"]), 2)

    def test_folder_matching_includes_zero_byte_files_in_structure(self) -> None:
        _write_bytes(self.root / "dir_a" / "data.txt", b"hello")
        _write_bytes(self.root / "dir_b" / "data.txt", b"hello")
        _write_bytes(self.root / "dir_b" / "marker.empty", b"")

        code, out, err = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["folder_groups"], [])
        self.assertEqual(len(data["file_groups"]), 1)

    def test_file_and_folder_groups_sorted_and_exclusions(self) -> None:
        # Small file group (reclaimable = 10) vs big file group (reclaimable = 200).
        _write_bytes(self.root / "s1.bin", b"a" * 10)
        _write_bytes(self.root / "s2.bin", b"a" * 10)
        _write_bytes(self.root / "b1.bin", b"b" * 100)
        _write_bytes(self.root / "b2.bin", b"b" * 100)
        _write_bytes(self.root / "b3.bin", b"b" * 100)

        # Empty folders must be excluded from standalone folder groups.
        (self.root / "empty_a").mkdir()
        (self.root / "empty_b").mkdir()

        # Folder containing skipped hidden entry must be excluded from folder matching.
        _write_bytes(self.root / "skip_a" / "x.txt", b"same")
        _write_bytes(self.root / "skip_a" / ".secret", b"1")
        _write_bytes(self.root / "skip_b" / "x.txt", b"same")
        _write_bytes(self.root / "skip_b" / ".secret", b"1")

        # Two valid duplicate folder pairs with different reclaimable sizes.
        _write_bytes(self.root / "small_f1" / "f.bin", b"1" * 20)
        _write_bytes(self.root / "small_f2" / "f.bin", b"1" * 20)
        _write_bytes(self.root / "big_f1" / "f.bin", b"2" * 50)
        _write_bytes(self.root / "big_f2" / "f.bin", b"2" * 50)
        _write_bytes(self.root / "big_f3" / "f.bin", b"2" * 50)

        code_json, out_json, err_json = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code_json, 0, err_json)
        data = json.loads(out_json)

        file_reclaim = [g["reclaimable_bytes"] for g in data["file_groups"]]
        self.assertEqual(file_reclaim, sorted(file_reclaim, reverse=True))
        self.assertEqual(data["reclaimable_file_bytes"], sum(file_reclaim))

        folder_paths = [g["paths"] for g in data["folder_groups"]]
        self.assertEqual(folder_paths, [
            ["big_f1", "big_f2", "big_f3"],
            ["small_f1", "small_f2"],
        ])
        folder_reclaim = [g["size_per_folder"] * (g["count"] - 1) for g in data["folder_groups"]]
        self.assertEqual(folder_reclaim, [100, 20])

        # Verify CSV format header and rows.
        code_csv, out_csv, err_csv = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "csv"
        ])
        self.assertEqual(code_csv, 0, err_csv)
        rows = list(csv.reader(io.StringIO(out_csv)))
        self.assertEqual(rows[0], [
            "kind", "group", "count", "item_size_bytes",
            "reclaimable_bytes", "file_count", "digest", "path",
        ])
        kinds = {r[0] for r in rows[1:]}
        self.assertEqual(kinds, {"file", "folder"})

    def test_include_hidden_affects_duplicates_only(self) -> None:
        _write_bytes(self.root / ".dot_a", b"secret-dup")
        _write_bytes(self.root / ".hidden_dir" / "dot_b", b"secret-dup")

        # Without --include-hidden: skipped.
        code1, out1, err1 = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code1, 0, err1)
        self.assertEqual(json.loads(out1)["file_groups"], [])

        # With --include-hidden: included.
        code2, out2, err2 = _run_cli([
            "--folder", str(self.root), "--duplicates", "--include-hidden", "--format", "json"
        ])
        self.assertEqual(code2, 0, err2)
        d2 = json.loads(out2)
        self.assertEqual(len(d2["file_groups"]), 1)
        self.assertEqual(d2["file_groups"][0]["paths"], [".dot_a", ".hidden_dir/dot_b"])

        # Organize mode still skips hidden files even when --include-hidden is passed.
        code_org, _, err_org = _run_cli([
            "--folder", str(self.root),
            "--apply",
            "--include-hidden",
            "--history-file", str(self.history),
        ])
        self.assertEqual(code_org, 0, err_org)
        self.assertTrue((self.root / ".dot_a").exists())

    def test_exclude_matches_entry_name_and_relative_posix_path(self) -> None:
        _write_bytes(self.root / "keep1.bin", b"payload")
        _write_bytes(self.root / "keep2.bin", b"payload")
        _write_bytes(self.root / "skip.tmp2", b"payload")
        _write_bytes(self.root / "sub" / "exact.bin", b"payload")

        code, out, err = _run_cli([
            "--folder", str(self.root),
            "--duplicates",
            "--format", "json",
            "--exclude", "*.tmp2",
            "--exclude", "sub/exact.bin",
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(len(data["file_groups"]), 1)
        self.assertEqual(data["file_groups"][0]["paths"], ["keep1.bin", "keep2.bin"])
        self.assertTrue(any("skip.tmp2" in s for s in data["skipped"]))
        self.assertTrue(any("sub/exact.bin" in s for s in data["skipped"]))

    def test_json_output_is_strictly_valid_with_no_banner(self) -> None:
        _write_bytes(self.root / "a.txt", b"hello")
        _write_bytes(self.root / "b.txt", b"hello")

        code, out, err = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.lstrip().startswith("{"))
        parsed = json.loads(out)
        self.assertEqual(parsed["version"], "2.0.0")
        self.assertNotIn("DUPLICATE REPORT", out)

    def test_unreadable_file_and_directory_exit_1(self) -> None:
        if _is_root_user():
            self.skipTest("running as root ignores POSIX read permissions")

        unreadable_file_1 = _write_bytes(self.root / "u1.bin", b"same")
        unreadable_file_2 = _write_bytes(self.root / "u2.bin", b"same")
        unreadable_dir = self.root / "locked_dir"
        unreadable_dir.mkdir()

        os.chmod(unreadable_file_1, 0o000)
        os.chmod(unreadable_dir, 0o000)
        try:
            code, out, _ = _run_cli([
                "--folder", str(self.root), "--duplicates", "--format", "json"
            ])
        finally:
            os.chmod(unreadable_file_1, 0o644)
            os.chmod(unreadable_dir, 0o755)

        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertTrue(any("u1.bin" in e for e in data["errors"]))
        self.assertTrue(any("locked_dir" in e for e in data["errors"]))
        self.assertTrue(unreadable_file_2.exists())

    def test_cli_version_flag(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "file-organizer 2.0.0")


class TestAuditRegressionFixes(BaseOrganizerTest):
    def test_keyboard_interrupt_during_apply_flushes_completed_moves(self) -> None:
        _write_text(self.root / "a.txt", "alpha")
        _write_text(self.root / "b.txt", "beta")

        real_move = fo.move_without_overwriting
        calls = 0

        def interrupt_on_second(move, config, name_max, *, root_fd=None):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt()
            return real_move(move, config, name_max, root_fd=root_fd)

        with mock.patch.object(fo, "move_without_overwriting", side_effect=interrupt_on_second):
            code, _, err = _run_cli([
                "--folder", str(self.root),
                "--apply",
                "--history-file", str(self.history),
            ])

        self.assertEqual(code, 130)
        self.assertIn("Stopped.", err)
        records = _read_jsonl(self.history)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["type"], "run")
        moves = records[0]["moves"]
        assert isinstance(moves, list)
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["source"], "a.txt")

    def test_symlinked_history_and_config_are_rejected(self) -> None:
        target_hist = _write_text(self.base / "target_history.jsonl", "")
        self.history.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target_hist, self.history)

        with self.assertRaises(OSError) as ctx_append:
            fo._append_history(self.history, {"type": "test"})
        self.assertEqual(ctx_append.exception.errno, errno.ELOOP)

        with self.assertRaises(OSError) as ctx_load:
            fo._load_history_runs(self.history)
        self.assertEqual(ctx_load.exception.errno, errno.ELOOP)

        target_cfg = _write_text(self.base / "target_config.json", "{}")
        link_cfg = self.base / "link_config.json"
        os.symlink(target_cfg, link_cfg)

        with self.assertRaises(OSError) as ctx_cfg:
            fo.load_config(link_cfg, explicit=True)
        self.assertEqual(ctx_cfg.exception.errno, errno.ELOOP)

    def test_preexisting_history_permissions_tightened_to_0600(self) -> None:
        _write_text(self.history, "")
        os.chmod(self.history, 0o644)
        self.assertEqual(os.stat(self.history).st_mode & 0o777, 0o644)

        fo._append_history(self.history, {"type": "note", "run_id": "r1"})
        self.assertEqual(os.stat(self.history).st_mode & 0o777, 0o600)

    def test_partial_undo_cleans_up_created_dirs_on_retry(self) -> None:
        # a.txt is moved first (records created_dirs=["Documents"]); b.txt second.
        # Undo processes in reverse order: b.txt reverts first, a.txt fails with blocker.
        # Put created_dirs on b.txt (which reverts in attempt 1 while Documents still holds a.txt).
        _write_text(self.root / "Documents" / "a.txt", "data-a")
        _write_text(self.root / "Documents" / "b.txt", "data-b")
        sig_a = list(fo.content_signature((self.root / "Documents" / "a.txt").lstat()))
        sig_b = list(fo.content_signature((self.root / "Documents" / "b.txt").lstat()))
        fo._append_history(self.history, {
            "type": "run",
            "run_id": "run-dirs",
            "timestamp": "2026-01-01T00:00:00Z",
            "root": str(self.root),
            "moves": [
                {
                    "source": "a.txt",
                    "destination": "Documents/a.txt",
                    "signature": sig_a,
                    "created_dirs": [],
                },
                {
                    "source": "b.txt",
                    "destination": "Documents/b.txt",
                    "signature": sig_b,
                    "created_dirs": ["Documents"],
                },
            ],
        })
        _write_text(self.root / "a.txt", "blocker")

        code1, _, err1 = _run_cli(["--undo", "--history-file", str(self.history)])
        self.assertEqual(code1, 1)
        self.assertIn("already exists", err1)
        self.assertTrue((self.root / "Documents").is_dir())
        self.assertTrue((self.root / "b.txt").exists())

        (self.root / "a.txt").unlink()
        code2, out2, err2 = _run_cli(["--undo", "--history-file", str(self.history)])
        self.assertEqual(code2, 0, err2)
        self.assertIn("Run marked undone.", out2)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "Documents").exists())

    def test_corrupt_history_unhashable_destination_does_not_crash(self) -> None:
        fo._append_history(self.history, {
            "type": "run",
            "run_id": "bad-dest",
            "timestamp": "2026-01-01T00:00:00Z",
            "root": str(self.root),
            "moves": [
                {"source": "a.txt", "destination": [], "signature": [1, 2, 3, 4, 5]},
                {"source": "b.txt", "destination": {}, "signature": [1, 2, 3, 4, 5]},
            ],
        })
        fo._append_history(self.history, {
            "type": "undo_partial",
            "run_id": "bad-dest",
            "timestamp": "2026-01-01T00:01:00Z",
            "reverted": ["other.txt"],
        })

        code, _, err = _run_cli(["--undo", "--history-file", str(self.history)])
        self.assertEqual(code, 1)
        self.assertIn("unsafe relative path", err)

    def test_parse_size_overflow_newline_fractional_and_precision(self) -> None:
        self.assertEqual(fo.parse_size("9007199254740993"), 9007199254740993)
        self.assertEqual(fo.parse_size("1.5KiB"), 1536)

        for bad in ("9" * 400, "10\n", "1.9B", "10B\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fo.parse_size(bad)

    def test_duplicates_csv_writes_errors_to_stderr_and_keeps_stdout_valid(self) -> None:
        if _is_root_user():
            self.skipTest("running as root ignores POSIX read permissions")

        _write_bytes(self.root / "dup1.bin", b"same-data")
        _write_bytes(self.root / "dup2.bin", b"same-data")
        locked = self.root / "locked_dir"
        locked.mkdir()
        os.chmod(locked, 0o000)
        try:
            code, out, err = _run_cli([
                "--folder", str(self.root), "--duplicates", "--format", "csv"
            ])
        finally:
            os.chmod(locked, 0o755)

        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)
        self.assertIn("locked_dir", err)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0], [
            "kind", "group", "count", "item_size_bytes",
            "reclaimable_bytes", "file_count", "digest", "path",
        ])
        self.assertEqual(len(rows), 3)
        self.assertEqual({r[0] for r in rows[1:]}, {"file"})

    def test_surrogateescape_filename_in_json_and_csv(self) -> None:
        bad_name_1 = os.fsdecode(b"dup_\xff_1.bin")
        bad_name_2 = os.fsdecode(b"dup_\xff_2.bin")
        _write_bytes(self.root / bad_name_1, b"surrogate-dup")
        _write_bytes(self.root / bad_name_2, b"surrogate-dup")

        code_json, out_json, err_json = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code_json, 0, err_json)
        out_json.encode("ascii")  # ensure_ascii=True
        data = json.loads(out_json)
        self.assertEqual(len(data["file_groups"]), 1)

        code_csv, out_csv, err_csv = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "csv"
        ])
        self.assertEqual(code_csv, 0, err_csv)
        out_csv.encode("utf-8", errors="strict")
        rows = list(csv.reader(io.StringIO(out_csv)))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all("\\udcff" in r[7] for r in rows[1:]))

    def test_hardlinked_duplicate_folders_report_zero_reclaimable(self) -> None:
        src = _write_bytes(self.root / "folder_a" / "payload.bin", b"X" * 128)
        dst = self.root / "folder_b" / "payload.bin"
        dst.parent.mkdir()
        os.link(src, dst)

        code_json, out_json, err_json = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code_json, 0, err_json)
        data = json.loads(out_json)
        self.assertEqual(len(data["folder_groups"]), 1)
        self.assertEqual(data["folder_groups"][0]["reclaimable_bytes"], 0)

        code_csv, out_csv, err_csv = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "csv"
        ])
        self.assertEqual(code_csv, 0, err_csv)
        rows = list(csv.reader(io.StringIO(out_csv)))
        folder_rows = [r for r in rows[1:] if r[0] == "folder"]
        self.assertEqual(len(folder_rows), 2)
        self.assertTrue(all(r[4] == "0" for r in folder_rows))

    def test_partial_threshold_boundary_exact_vs_plus_one(self) -> None:
        exact_dir = self.base / "exact_threshold"
        exact_dir.mkdir()
        exact_data = b"A" * fo.PARTIAL_THRESHOLD
        _write_bytes(exact_dir / "f1.bin", exact_data)
        _write_bytes(exact_dir / "f2.bin", exact_data)

        with mock.patch.object(fo, "_hash_partial_file", wraps=fo._hash_partial_file) as spy_exact:
            code_e, out_e, err_e = _run_cli([
                "--folder", str(exact_dir), "--duplicates", "--format", "json"
            ])
        self.assertEqual(code_e, 0, err_e)
        self.assertEqual(spy_exact.call_count, 0)
        self.assertEqual(len(json.loads(out_e)["file_groups"]), 1)

        over_dir = self.base / "over_threshold"
        over_dir.mkdir()
        over_data = b"B" * (fo.PARTIAL_THRESHOLD + 1)
        _write_bytes(over_dir / "f1.bin", over_data)
        _write_bytes(over_dir / "f2.bin", over_data)

        with mock.patch.object(fo, "_hash_partial_file", wraps=fo._hash_partial_file) as spy_over:
            code_o, out_o, err_o = _run_cli([
                "--folder", str(over_dir), "--duplicates", "--format", "json"
            ])
        self.assertEqual(code_o, 0, err_o)
        self.assertEqual(spy_over.call_count, 2)
        self.assertEqual(len(json.loads(out_o)["file_groups"]), 1)

    def test_example_config_loads_cleanly(self) -> None:
        example_path = REPO_ROOT / "contrib" / "config.example.json"
        loaded = fo.load_config(example_path, explicit=True)
        self.assertIn("3DModels", loaded.categories)
        self.assertEqual(loaded.min_size, 1)

    def test_fifo_inside_subdirectory_excludes_folder_from_groups(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("mkfifo not supported")
        _write_bytes(self.root / "dir_a" / "same.bin", b"same")
        _write_bytes(self.root / "dir_b" / "same.bin", b"same")
        os.mkfifo(self.root / "dir_a" / "pipe")

        code, out, err = _run_cli([
            "--folder", str(self.root), "--duplicates", "--format", "json"
        ])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["folder_groups"], [])
        self.assertEqual(len(data["file_groups"]), 1)
        self.assertTrue(any("dir_a/pipe" in s for s in data["skipped"]))

    def test_fit_filename_rejects_zero_budget_without_number(self) -> None:
        with self.assertRaises(OSError) as ctx:
            fo._fit_filename("report", ".tar.gz", None, len(".tar.gz"))
        self.assertEqual(ctx.exception.errno, errno.ENAMETOOLONG)

    def test_category_whitespace_control_and_dotdot_extension_rejected(self) -> None:
        for bad_cat in ("   ", "bad\nname", "bad\x7fname"):
            with self.subTest(bad_cat=bad_cat):
                with self.assertRaises(ValueError):
                    fo._validate_category_name(bad_cat)
        with self.assertRaises(ValueError):
            fo._validate_extensions([".."], "Docs")


if __name__ == "__main__":
    unittest.main()
