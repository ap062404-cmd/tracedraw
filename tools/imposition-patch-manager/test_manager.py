#!/usr/bin/env python3
"""Unit tests for the lightweight Imposition Patch Manager."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manager


class ValidateDebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.deb = Path(self.temp.name) / "candidate.deb"
        self.deb.write_bytes(b"test deb payload")
        self.digest = hashlib.sha256(b"test deb payload").hexdigest()
        self.fields = {
            "Package": manager.PACKAGE,
            "Version": "1.2.3",
            "Architecture": manager.ARCH,
        }
        self.files = set(manager.EXPECTED_FILES)

    def tearDown(self):
        self.temp.cleanup()

    def fake_run(self, args, check=True):
        class Result:
            returncode = 0
            stdout = ""
            stderr = ""
        result = Result()
        if args[1:3] == ["-f", str(self.deb)]:
            result.stdout = self.fields[args[3]] + "\n"
        elif args[1:3] == ["-c", str(self.deb)]:
            result.stdout = "\n".join(
                "-rw-r--r-- root/root 1 2026-01-01 00:00 ."+path
                for path in sorted(self.files)
            )
        else:
            raise AssertionError(args)
        return result

    def test_accepts_expected_isolated_amd64_package(self):
        with patch.object(manager, "run", side_effect=self.fake_run):
            version, digest = manager.validate_deb(self.deb)
        self.assertEqual(version, "1.2.3")
        self.assertEqual(digest, self.digest)

    def test_rejects_wrong_package_name(self):
        self.fields["Package"] = "tracedraw"
        with patch.object(manager, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(manager.ManagerError, "Paket salah"):
                manager.validate_deb(self.deb)

    def test_rejects_wrong_architecture(self):
        self.fields["Architecture"] = "arm64"
        with patch.object(manager, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(manager.ManagerError, "tidak didukung"):
                manager.validate_deb(self.deb)

    def test_rejects_missing_required_file(self):
        self.files.remove("/usr/bin/tracedraw-imposition")
        with patch.object(manager, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(manager.ManagerError, "tidak lengkap"):
                manager.validate_deb(self.deb)

    def test_rejects_official_trace_draw_paths(self):
        self.files.add("/usr/bin/tracedraw")
        with patch.object(manager, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(manager.ManagerError, "menimpa TraceDraw resmi"):
                manager.validate_deb(self.deb)

    def test_rejects_non_deb_file(self):
        not_deb = Path(self.temp.name) / "candidate.zip"
        not_deb.write_bytes(b"not a deb")
        with self.assertRaisesRegex(manager.ManagerError, "file .deb"):
            manager.validate_deb(not_deb)


class HistoryTests(unittest.TestCase):
    def test_save_and_load_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(manager, "STATE_DIR", root), patch.object(
                manager, "MANIFEST", root / "history.json"
            ):
                expected = {
                    "package": manager.PACKAGE,
                    "active_version": "1.2.3",
                    "installs": [{"version": "1.2.3", "sha256": "abc", "file": "/tmp/a.deb"}],
                }
                manager.save_history(expected)
                self.assertEqual(manager.load_history(), expected)

    def test_rejects_corrupt_history(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "history.json"
            manifest.write_text("{broken", encoding="utf-8")
            with patch.object(manager, "MANIFEST", manifest):
                with self.assertRaisesRegex(manager.ManagerError, "riwayat manager rusak"):
                    manager.load_history()


if __name__ == "__main__":
    unittest.main()
