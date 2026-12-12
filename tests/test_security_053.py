"""Security fixes for 0.5.3. Each test rebuilds one reviewed attack."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import pwd
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_security", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


scan = load_scan()


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
    )
    return result.stdout


def init_repo(path: Path, email: str = "me@x.com") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", email)
    git(path, "config", "user.name", "Test")
    return path


def commit_file(repo: Path, name: str, subject: str) -> None:
    (repo / name).write_text(name + "\n", encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-m", subject)


def watch(roots):
    saved = (g.validate_root, g.expand_root)
    g.validate_root = lambda raw: True
    g.expand_root = lambda raw_root, home: Path(raw_root)
    return saved


def unwatch(saved) -> None:
    g.validate_root, g.expand_root = saved


class OutsideGitTests(unittest.TestCase):
    def test_a_symlinked_git_does_not_import_the_outside_repo(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            private = init_repo(home / "private-notes")
            commit_file(private, "secret.md", "PRIVATE-SUBJECT-TOKEN")
            watched = home / "watched"
            innocent = watched / "looks-harmless"
            innocent.mkdir(parents=True)
            (innocent / ".git").symlink_to(private / ".git")
            saved = watch([watched])
            try:
                found = scan.discover_repos([str(watched)])
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "sources": {"git": True, "files": False},
                })
                forced = scan._git_probe(settings, [innocent], date.today())
                discovered = scan._git_probe(settings, found, date.today())
            finally:
                unwatch(saved)
            self.assertEqual(found, [])
            self.assertIsInstance(discovered, g.ProbeOff)
            blob = json.dumps(list(forced.events))
            self.assertNotIn("PRIVATE-SUBJECT-TOKEN", blob)
            self.assertNotIn("private-notes", blob)
            self.assertNotIn(str(private), scan.repo_label(innocent))

    def test_an_outside_commondir_is_not_a_project_label(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            private = init_repo(home / "private-notes")
            commit_file(private, "secret.md", "PRIVATE-SUBJECT-TOKEN")
            pointer = home / "pointer"
            pointer.mkdir()
            (pointer / "commondir").write_text(str(private / ".git") + "\n", encoding="utf-8")
            watched = home / "watched"
            innocent = watched / "looks-harmless"
            innocent.mkdir(parents=True)
            (innocent / ".git").write_text(f"gitdir: {pointer}\n", encoding="utf-8")
            saved = watch([watched])
            try:
                found = scan.discover_repos([str(watched)])
                label = scan.repo_label(innocent)
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "sources": {"git": True, "files": False},
                })
                probe = scan._git_probe(settings, [innocent], date.today())
            finally:
                unwatch(saved)
            self.assertEqual(found, [])
            self.assertNotIn("private-notes", label)
            self.assertNotIn(str(private), label)
            self.assertNotIn("PRIVATE-SUBJECT-TOKEN", json.dumps(list(probe.events)))

    def test_a_linked_worktree_inside_the_root_still_counts(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            main = init_repo(root / "garden")
            commit_file(main, "a.py", "start")
            sibling = root / "garden-wt"
            git(main, "worktree", "add", "-b", "feature", str(sibling))
            commit_file(sibling, "b.py", "feature work")
            saved = watch([root])
            try:
                found = scan.discover_repos([str(root)])
                labels = {scan.repo_label(path) for path in found}
            finally:
                unwatch(saved)
            self.assertIn(sibling.resolve(), {path.resolve() for path in found})
            self.assertEqual(labels, {scan.repo_label(main)})
            self.assertNotIn("private-notes", " ".join(labels))


class ForeignGitTests(unittest.TestCase):
    def test_another_uids_git_dir_is_not_imported(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo = init_repo(root / "foreign")
            commit_file(repo, "a.py", "FOREIGN-SUBJECT-TOKEN")
            git_dir = repo / ".git"
            st = git_dir.lstat()
            other = pwd.getpwnam("nobody")
            chown = subprocess.run(
                ["sudo", "-n", "chown", f"{other.pw_uid}:{other.pw_gid}", str(git_dir)],
                capture_output=True, text=True, check=False,
            )
            chowned = chown.returncode == 0 and git_dir.lstat().st_uid == other.pw_uid
            saved_uid = os.getuid
            if not chowned:
                os.getuid = lambda: st.st_uid + 1
            saved = watch([root])
            try:
                visible = subprocess.run(
                    ["git", "-c", "safe.directory=*", "-C", str(repo), "log", "-1", "--format=%s"],
                    capture_output=True, text=True, check=False,
                )
                found = scan.discover_repos([str(root)])
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "sources": {"git": True, "files": False},
                })
                probe = scan._git_probe(settings, [repo], date.today())
            finally:
                unwatch(saved)
                os.getuid = saved_uid
                if chowned:
                    subprocess.run(
                        ["sudo", "-n", "chown", f"{st.st_uid}:{st.st_gid}", str(git_dir)],
                        check=False,
                    )
            if chowned:
                self.assertIn("FOREIGN-SUBJECT-TOKEN", visible.stdout)
            self.assertEqual(found, [])
            self.assertNotIn("FOREIGN-SUBJECT-TOKEN", json.dumps(list(probe.events)))


class EmailGapTests(unittest.TestCase):
    def test_a_different_local_address_is_not_counted_and_the_hint_hides_it(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "work", email="work@x.com")
            commit_file(repo, "a.py", "local identity")
            real = scan._git_config

            def fake(repo_arg, key):
                if repo_arg is None and key == "user.email":
                    return "home@x.com"
                return real(repo_arg, key)

            scan._git_config = fake
            try:
                auto = g.normalize_settings({
                    "authorEmails": ["home@x.com"],
                    "sources": {"git": True},
                })
                missed = scan._git_probe(auto, [repo], date.today())
                gaps = list(scan._email_gaps)
                override = g.normalize_settings({
                    "authorEmails": ["home@x.com"],
                    "repoEmails": {scan.repo_label(repo): ["work@x.com"]},
                    "sources": {"git": True},
                })
                counted = scan._git_probe(override, [repo], date.today())
            finally:
                scan._git_config = real
            self.assertEqual(missed.events, ())
            self.assertTrue(gaps)
            activity: dict = {"projects": []}
            g.attach_email_hints(activity, gaps)
            blob = json.dumps(activity)
            self.assertIn(g.EMAIL_GAP_HINT, blob)
            self.assertNotIn("work@x.com", blob)
            self.assertNotIn("home@x.com", blob)
            self.assertEqual(counted.events[0]["subject"], "local identity")
            self.assertEqual(scan._email_gaps, [])
            panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
            self.assertIn("modelData.emailHint", panel)
            self.assertIn("textFormat: Text.PlainText", panel)


class HistoryCapTests(unittest.TestCase):
    def test_git_log_file_events_and_worktrees_are_capped(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo = init_repo(root / "repo")
            for name in ("oldest", "middle", "newest"):
                commit_file(repo, f"{name}.py", name)
            main = init_repo(root / "garden")
            commit_file(main, "a.py", "start")
            for branch in ("one", "two"):
                git(main, "worktree", "add", "-b", branch, str(root / f"wt-{branch}"))
            loose = root / "loose"
            loose.mkdir()
            for index in range(3):
                (loose / f"f{index}.py").write_text("x\n", encoding="utf-8")
            saved_caps = (scan._GIT_LOG_CAP, scan._FILE_EVENT_CAP, scan._WORKTREE_CAP)
            scan._GIT_LOG_CAP = 2
            scan._FILE_EVENT_CAP = 2
            scan._WORKTREE_CAP = 1
            scan._scan_limits.clear()
            saved = watch([root])
            try:
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "roots": [str(root)],
                    "sources": {"git": True, "files": True},
                })
                git_probe = scan._git_probe(settings, [repo], date.today())
                state = g.parse_scan_state(None)
                midnight = datetime(2026, 1, 1).timestamp()
                file_probe = scan._file_probe(settings, [], state, midnight)
                found = scan.discover_repos([str(root)])
                now = datetime(2026, 6, 1, 12, 0).timestamp()
                plan = g.plan_scan(
                    state, [], file_probe, g.ProbeOff(), g.ProbeOff(), now, midnight,
                )
            finally:
                unwatch(saved)
                scan._GIT_LOG_CAP, scan._FILE_EVENT_CAP, scan._WORKTREE_CAP = saved_caps
            subjects = [event["subject"] for event in git_probe.events]
            self.assertEqual(subjects, ["newest", "middle"])
            self.assertNotIn("oldest", subjects)
            self.assertIsInstance(file_probe, g.ProbeFailed)
            self.assertEqual(len(file_probe.events), 2)
            self.assertEqual(plan.state.file_windows, ())
            worktrees = [path for path in found if path.name.startswith("wt-")]
            self.assertEqual(len(worktrees), 1)
            self.assertTrue({"git", "files", "worktrees"} <= scan._scan_limits)
            panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
            self.assertIn("Some history was left out.", panel)

    def test_the_ledger_byte_cap_drops_the_oldest_lines_after_compaction(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "ledger.jsonl"
            old = json.dumps({"day": "2020-01-01", "subject": "OLD-SECRET"})
            recent = [
                json.dumps({"day": "2026-12-12", "n": index, "pad": "x" * 40})
                for index in range(6)
            ]
            ledger.write_text(old + "\n" + "\n".join(recent) + "\n", encoding="utf-8")
            saved_path = scan.LEDGER_PATH
            saved_cap = scan._LEDGER_BYTE_CAP
            scan.LEDGER_PATH = ledger
            scan._LEDGER_BYTE_CAP = 120
            scan._scan_limits.clear()
            try:
                scan._compact_ledger(date(2026, 12, 12))
                events = scan.load_ledger()
                again = scan.load_ledger()
            finally:
                scan.LEDGER_PATH = saved_path
                scan._LEDGER_BYTE_CAP = saved_cap
            blob = json.dumps(events)
            self.assertNotIn("OLD-SECRET", blob)
            self.assertNotIn("2020-01-01", blob)
            self.assertTrue(events)
            self.assertLess(ledger.stat().st_size, 120 + 80)
            self.assertEqual(events, again)
            self.assertIn("ledger", scan._scan_limits)


class TimeoutGroupTests(unittest.TestCase):
    def test_a_timeout_kills_the_grandchild(self):
        with tempfile.TemporaryDirectory() as raw:
            pidfile = Path(raw) / "child"
            code = (
                "import os, sys, time\n"
                "pid = os.fork()\n"
                "if pid == 0:\n"
                "    os.execvp('sleep', ['sleep', '60'])\n"
                "open(sys.argv[1], 'w').write(str(pid))\n"
                "time.sleep(60)\n"
            )
            code_num, _stdout, failure = scan._run_cmd(
                [sys.executable, "-c", code, str(pidfile)],
                timeout=2,
            )
            self.assertIsNone(code_num)
            self.assertEqual(failure, "timeout")
            self.assertTrue(pidfile.is_file())
            pid = int(pidfile.read_text(encoding="utf-8"))
            alive = True
            deadline = time.time() + 2
            while time.time() < deadline:
                try:
                    os.kill(pid, 0)
                except OSError:
                    alive = False
                    break
                time.sleep(0.05)
            if alive:
                os.kill(pid, signal.SIGKILL)
            self.assertFalse(alive)


class GitEnvTests(unittest.TestCase):
    def test_inherited_git_dir_cannot_select_another_repo(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            private = init_repo(root / "private")
            commit_file(private, "a.py", "PRIVATE-ENV-TOKEN")
            public = init_repo(root / "public")
            commit_file(public, "b.py", "public-subject")
            keys = (
                "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                "GIT_INDEX_FILE", "GIT_NAMESPACE", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
            )
            saved = {key: os.environ.get(key) for key in keys}
            os.environ["GIT_DIR"] = str(private / ".git")
            os.environ["GIT_WORK_TREE"] = str(private)
            os.environ["GIT_CONFIG_COUNT"] = "1"
            os.environ["GIT_CONFIG_KEY_0"] = "safe.directory"
            os.environ["GIT_CONFIG_VALUE_0"] = "*"
            try:
                child = scan._git_child_env()
                for key in keys:
                    self.assertNotIn(key, child)
                self.assertIn(scan._GIT_BLANK_ENV, child)
                subject = scan._git(public, ["log", "-1", "--format=%s"]).strip()
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertEqual(subject, "public-subject")
            self.assertNotIn("PRIVATE-ENV-TOKEN", subject)


class UnitInstallTests(unittest.TestCase):
    def test_a_symlinked_unit_dir_is_refused_and_whitespace_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            real = root / "real"
            real.mkdir()
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            self.assertEqual(scan.install_timer(link, run_systemctl=False), 1)
            self.assertEqual(list(real.iterdir()), [])
            saved = scan.PLUGIN_ROOT
            scan.PLUGIN_ROOT = Path("/tmp/garden files")
            try:
                self.assertEqual(scan._service_root(), "")
                dest = root / "units"
                self.assertEqual(scan.install_timer(dest, run_systemctl=False), 1)
                self.assertFalse((dest / "garden-scan.service").exists())
            finally:
                scan.PLUGIN_ROOT = saved
            dest = root / "ok"
            self.assertEqual(scan.install_timer(dest, run_systemctl=False), 0)
            text = (dest / "garden-scan.service").read_text(encoding="utf-8")
            self.assertIn(f'ExecStart=/usr/bin/python3 "{saved}/bin/garden-scan"', text)
            mode = (dest / "garden-scan.service").stat().st_mode & 0o777
            self.assertEqual(mode, 0o644)
