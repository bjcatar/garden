"""Tests for garden-scan --install-timer with a fake prefix. No systemd."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_timer", str(path))
    spec = importlib.util.spec_from_loader("garden_scan_timer", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


scan = load_scan()


class InstallTimerTests(unittest.TestCase):
    def test_install_copies_units_under_prefix(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "systemd" / "user"
            rc = scan.install_timer(dest, run_systemctl=False)
            self.assertEqual(rc, 0)
            self.assertTrue((dest / "garden-scan.service").is_file())
            self.assertTrue((dest / "garden-scan.timer").is_file())
            text = (dest / "garden-scan.service").read_text(encoding="utf-8")
            quoted = f'ExecStart=/usr/bin/python3 "{scan.PLUGIN_ROOT}/bin/garden-scan"'
            self.assertIn(quoted, text)
            self.assertNotIn("%h/.config/omarchy/plugins/bjcatar.garden", text)

    def test_a_failed_stage_does_not_replace_the_live_units(self):
        orig = scan._write_private

        def flaky(path, text, mode):
            if path.name == ".garden-scan.timer.garden-tmp":
                raise OSError("full")
            return orig(path, text, mode)

        scan._write_private = flaky
        try:
            with tempfile.TemporaryDirectory() as raw:
                dest = Path(raw) / "user"
                self.assertEqual(scan.install_timer(dest, run_systemctl=False), 1)
                self.assertFalse((dest / "garden-scan.service").exists())
                self.assertFalse((dest / "garden-scan.timer").exists())
                self.assertEqual(list(dest.glob(".*")), [])
        finally:
            scan._write_private = orig

    def test_install_is_idempotent(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "user"
            self.assertEqual(scan.install_timer(dest, run_systemctl=False), 0)
            self.assertEqual(scan.install_timer(dest, run_systemctl=False), 0)
            self.assertEqual(len(list(dest.glob("garden-scan.*"))), 2)

    def test_uninstall_removes_units(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "user"
            scan.install_timer(dest, run_systemctl=False)
            rc = scan.uninstall_timer(dest, run_systemctl=False)
            self.assertEqual(rc, 0)
            self.assertFalse((dest / "garden-scan.service").exists())
            self.assertFalse((dest / "garden-scan.timer").exists())

    def test_uninstall_missing_is_ok(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "user"
            dest.mkdir()
            self.assertEqual(scan.uninstall_timer(dest, run_systemctl=False), 0)

    def test_install_rejects_a_path_that_would_change_the_unit(self):
        orig = scan.PLUGIN_ROOT
        try:
            for text in ("/tmp/garden\nExecStart=/bin/true", "/tmp/garden%h"):
                scan.PLUGIN_ROOT = Path(text)
                with tempfile.TemporaryDirectory() as raw:
                    dest = Path(raw) / "user"
                    self.assertEqual(scan.install_timer(dest, run_systemctl=False), 1)
                    self.assertFalse((dest / "garden-scan.service").exists())
        finally:
            scan.PLUGIN_ROOT = orig

    def test_unit_file_is_private_enough_when_umask_is_open(self):
        previous = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as raw:
                dest = Path(raw) / "user"
                self.assertEqual(scan.install_timer(dest, run_systemctl=False), 0)
                mode = stat.S_IMODE((dest / "garden-scan.service").stat().st_mode)
                self.assertEqual(mode & 0o022, 0)
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode) & 0o022, 0)
        finally:
            os.umask(previous)

    def test_timer_enabled_requires_the_unit_to_be_active(self):
        answers = {
            "is-enabled": (0, "enabled\n"),
            "is-active": (3, "inactive\n"),
        }

        def run(cmd, timeout, **kwargs):
            code, out = answers[cmd[2]]
            return code, out, None

        orig = scan._run_cmd
        scan._run_cmd = run
        try:
            self.assertFalse(scan.timer_enabled())
            answers["is-active"] = (0, "active\n")
            self.assertTrue(scan.timer_enabled())
        finally:
            scan._run_cmd = orig

    def test_uninstall_reports_systemctl_failure(self):
        orig = scan._systemctl_user
        scan._systemctl_user = lambda *args: False
        try:
            with tempfile.TemporaryDirectory() as raw:
                dest = Path(raw) / "user"
                dest.mkdir()
                rc = scan.uninstall_timer(dest, run_systemctl=True)
                self.assertEqual(rc, 1)
        finally:
            scan._systemctl_user = orig

    def test_install_reports_systemctl_failure(self):
        orig = scan._systemctl_user
        scan._systemctl_user = lambda *args: False
        try:
            with tempfile.TemporaryDirectory() as raw:
                rc = scan.install_timer(Path(raw) / "user", run_systemctl=True)
                self.assertEqual(rc, 1)
        finally:
            scan._systemctl_user = orig

    def test_a_symlinked_unit_file_is_not_read(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            secret = root / "secret"
            secret.write_text("UNIT-SECRET-TOKEN\n", encoding="utf-8")
            unit = root / "plugin" / "systemd"
            unit.mkdir(parents=True)
            (unit / "garden-scan.service").symlink_to(secret)
            saved = scan.PLUGIN_ROOT
            scan.PLUGIN_ROOT = root / "plugin"
            dest = root / "user"
            try:
                rc = scan.install_timer(dest, run_systemctl=False)
            finally:
                scan.PLUGIN_ROOT = saved
            self.assertEqual(rc, 1)
            self.assertFalse((dest / "garden-scan.service").exists())
            blob = ""
            if dest.exists():
                blob = "\n".join(
                    path.read_text(encoding="utf-8")
                    for path in dest.iterdir()
                    if path.is_file()
                )
            self.assertNotIn("UNIT-SECRET-TOKEN", blob)

    def test_an_oversized_unit_file_is_refused(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            unit = root / "plugin" / "systemd"
            unit.mkdir(parents=True)
            (unit / "garden-scan.service").write_bytes(b"A" * (scan._UNIT_READ_CAP + 1))
            saved = scan.PLUGIN_ROOT
            scan.PLUGIN_ROOT = root / "plugin"
            dest = root / "user"
            try:
                rc = scan.install_timer(dest, run_systemctl=False)
            finally:
                scan.PLUGIN_ROOT = saved
            self.assertEqual(rc, 1)
            self.assertFalse((dest / "garden-scan.service").exists())


if __name__ == "__main__":
    unittest.main()
