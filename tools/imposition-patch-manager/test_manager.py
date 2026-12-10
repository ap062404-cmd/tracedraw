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


class AdoptTests(unittest.TestCase):
    def test_adopts_matching_installed_deb_as_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            deb = root / "current.deb"
            deb.write_bytes(b"matching package")
            digest = hashlib.sha256(b"matching package").hexdigest()
            history = {"package": manager.PACKAGE, "installs": []}
            with (
                patch.object(manager, "require_root"),
                patch.object(manager, "installed_version", return_value="1.2.3"),
                patch.object(manager, "validate_deb", return_value=("1.2.3", digest)),
                patch.object(manager, "load_history", return_value=history),
                patch.object(manager, "VERSIONS_DIR", root / "managed-packages"),
                patch.object(manager, "save_history") as save,
            ):
                manager.adopt(deb)
            stored = root / "managed-packages" / f"{manager.PACKAGE}_1.2.3_{manager.ARCH}.deb"
            self.assertEqual(stored.read_bytes(), b"matching package")
            saved = save.call_args.args[0]
            self.assertEqual(saved["active_version"], "1.2.3")
            self.assertEqual(saved["installs"][0]["sha256"], digest)
            self.assertEqual(saved["installs"][0]["file"], str(stored))

    def test_refuses_adoption_when_deb_version_differs(self):
        with tempfile.TemporaryDirectory() as directory:
            deb = Path(directory) / "different.deb"
            deb.write_bytes(b"different package")
            with (
                patch.object(manager, "require_root"),
                patch.object(manager, "installed_version", return_value="1.2.3"),
                patch.object(manager, "validate_deb", return_value=("0.9.0", "digest")),
                patch.object(manager, "load_history", return_value={"package": manager.PACKAGE, "installs": []}),
            ):
                with self.assertRaisesRegex(manager.ManagerError, "tidak sama"):
                    manager.adopt(deb)

    def test_refuses_adoption_when_history_is_not_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            deb = Path(directory) / "current.deb"
            deb.write_bytes(b"matching package")
            digest = hashlib.sha256(b"matching package").hexdigest()
            history = {"package": manager.PACKAGE, "installs": [{"version": "1.0.0"}]}
            with (
                patch.object(manager, "require_root"),
                patch.object(manager, "installed_version", return_value="1.2.3"),
                patch.object(manager, "validate_deb", return_value=("1.2.3", digest)),
                patch.object(manager, "load_history", return_value=history),
            ):
                with self.assertRaisesRegex(manager.ManagerError, "Riwayat manager sudah berisi"):
                    manager.adopt(deb)


class InstallRecoveryTests(unittest.TestCase):
    def test_first_install_is_removed_when_history_commit_fails(self):
        with patch.object(manager, "run") as run_command:
            manager.restore_after_history_failure(None, {
                "package": manager.PACKAGE,
                "installs": [],
            })
        run_command.assert_called_once_with(["dpkg", "-r", manager.PACKAGE])

    def test_previous_managed_version_is_reinstalled(self):
        with tempfile.TemporaryDirectory() as directory:
            previous_deb = Path(directory) / "previous.deb"
            previous_deb.write_bytes(b"previous package")
            digest = hashlib.sha256(b"previous package").hexdigest()
            history = {
                "package": manager.PACKAGE,
                "installs": [{
                    "version": "1.0.0",
                    "sha256": digest,
                    "file": str(previous_deb),
                }],
            }
            with patch.object(manager, "validate_deb", return_value=("1.0.0", digest)), \
                 patch.object(manager, "run") as run_command:
                manager.restore_after_history_failure("1.0.0", history)
            run_command.assert_called_once_with(["dpkg", "-i", str(previous_deb)])

    def test_refuses_recovery_when_previous_package_is_missing(self):
        history = {
            "package": manager.PACKAGE,
            "installs": [{
                "version": "1.0.0",
                "sha256": "invalid",
                "file": "/missing/previous.deb",
            }],
        }
        with self.assertRaisesRegex(manager.ManagerError, "hilang atau checksum"):
            manager.restore_after_history_failure("1.0.0", history)


class RollbackRecoveryTests(unittest.TestCase):
    def test_active_version_is_restored_when_rollback_history_commit_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous_deb = root / "previous.deb"
            active_deb = root / "active.deb"
            previous_deb.write_bytes(b"previous package")
            active_deb.write_bytes(b"active package")
            previous_hash = hashlib.sha256(b"previous package").hexdigest()
            active_hash = hashlib.sha256(b"active package").hexdigest()
            history = {
                "package": manager.PACKAGE,
                "active_version": "2.0.0",
                "installs": [
                    {"version": "1.0.0", "sha256": previous_hash, "file": str(previous_deb)},
                    {"version": "2.0.0", "sha256": active_hash, "file": str(active_deb)},
                ],
            }
            with patch.object(manager, "require_root"), \
                 patch.object(manager, "installed_version", return_value="2.0.0"), \
                 patch.object(manager, "load_history", return_value=history), \
                 patch.object(manager, "validate_deb", side_effect=[("1.0.0", previous_hash), ("2.0.0", active_hash)]), \
                 patch.object(manager, "run") as run_command, \
                 patch.object(manager, "save_history", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(manager.ManagerError, "paket sudah dipulihkan"):
                    manager.rollback()
            self.assertEqual(run_command.call_args_list, [
                unittest.mock.call(["dpkg", "-i", str(previous_deb)]),
                unittest.mock.call(["dpkg", "-i", str(active_deb)]),
            ])

    def test_reports_both_errors_when_active_version_cannot_be_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous_deb = root / "previous.deb"
            active_deb = root / "active.deb"
            previous_deb.write_bytes(b"previous package")
            active_deb.write_bytes(b"active package")
            previous_hash = hashlib.sha256(b"previous package").hexdigest()
            active_hash = hashlib.sha256(b"active package").hexdigest()
            history = {
                "package": manager.PACKAGE,
                "active_version": "2.0.0",
                "installs": [
                    {"version": "1.0.0", "sha256": previous_hash, "file": str(previous_deb)},
                    {"version": "2.0.0", "sha256": active_hash, "file": str(active_deb)},
                ],
            }
            with patch.object(manager, "require_root"), \
                 patch.object(manager, "installed_version", return_value="2.0.0"), \
                 patch.object(manager, "load_history", return_value=history), \
                 patch.object(manager, "validate_deb", side_effect=[("1.0.0", previous_hash), ("2.0.0", active_hash)]), \
                 patch.object(manager, "run", side_effect=[None, manager.ManagerError("dpkg gagal")]), \
                 patch.object(manager, "save_history", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(manager.ManagerError, "Pemulihan ke versi aktif juga gagal"):
                    manager.rollback()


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
                with self.assertRaisesRegex(manager.ManagerError, "(?i)riwayat manager rusak"):
                    manager.load_history()


if __name__ == "__main__":
    unittest.main()
