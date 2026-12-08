from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import signal
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_link", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


scan = load_scan()


def git(cwd: Path, *args: str) -> str:
    import subprocess
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "me@x.com")
    git(path, "config", "user.name", "Test")
    return path


class LinkedWorktreeTests(unittest.TestCase):
    def test_linked_worktrees_merge_into_the_main_project(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            main = init_repo(root / "garden")
            (main / "a.py").write_text("a\n", encoding="utf-8")
            git(main, "add", "a.py")
            git(main, "commit", "-m", "start")
            sibling = root / "garden-wt"
            nested = main / "wt"
            git(main, "worktree", "add", "-b", "feature", str(sibling))
            git(main, "worktree", "add", "-b", "nested", str(nested))
            (sibling / "b.py").write_text("b\n", encoding="utf-8")
            (nested / "c.py").write_text("c\n", encoding="utf-8")
            git(sibling, "add", "b.py")
            git(sibling, "commit", "-m", "feature work")
            self.assertTrue((sibling / ".git").is_file())
            self.assertTrue((nested / ".git").is_file())
            saved_validate, saved_expand = g.validate_root, g.expand_root
            g.validate_root = lambda raw_root: True
            g.expand_root = lambda raw_root, home: Path(raw_root)
            try:
                found = scan.discover_repos([str(root)])
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "sources": {"files": True, "git": True, "agents": False},
                })
                events = []
                for repo in found:
                    events.extend(scan.file_events(repo, 0))
                probe = scan._git_probe(settings, found, date.today())
                events.extend(probe.events)
                main_label = scan.repo_label(main)
                labels = {scan.repo_label(path) for path in found}
                resolved = {path.resolve() for path in found}
            finally:
                g.validate_root, g.expand_root = saved_validate, saved_expand
        self.assertIn(nested.resolve(), resolved)
        self.assertEqual(labels, {main_label})
        self.assertNotIn(sibling.name, labels)
        self.assertNotIn(nested.name, labels)
        names = {event["repo"] for event in events}
        self.assertEqual(names, {main_label})
        paths = {event["path"] for event in events if event["type"] == "file"}
        self.assertIn("b.py", paths)
        self.assertIn("c.py", paths)
        feature = [event for event in events if event.get("subject") == "feature work"]
        self.assertEqual(len(feature), 1)
        self.assertEqual(feature[0]["repo"], main_label)
        self.assertNotIn(str(sibling), names)
        self.assertNotIn(str(nested), names)


class _MetadataBlocked(Exception):
    pass


def _within_a_second(fn):
    def _alarm(_signum, _frame):
        raise _MetadataBlocked("metadata read blocked")

    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(1)
    try:
        return fn()
    finally:
        signal.alarm(0)


class WorktreeMetadataTests(unittest.TestCase):
    def test_a_symlinked_git_file_is_not_a_linked_worktree(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pointer = root / "pointer"
            pointer.write_text("gitdir: /tmp/not-a-repo\n", encoding="utf-8")
            repo = root / "garden-wt"
            repo.mkdir()
            (repo / ".git").symlink_to(pointer)
            self.assertIsNone(_within_a_second(lambda: scan.linked_gitdir(repo)))
            self.assertEqual(_within_a_second(lambda: scan.main_checkout(repo)), repo)

    def test_a_fifo_gitdir_does_not_block_the_scan(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo = root / "garden-wt"
            repo.mkdir()
            os.mkfifo(repo / ".git")
            self.assertIsNone(_within_a_second(lambda: scan.linked_gitdir(repo)))
            self.assertEqual(_within_a_second(lambda: scan.main_checkout(repo)), repo)
            gitdir = root / "gitdir"
            gitdir.mkdir()
            os.mkfifo(gitdir / "commondir")
            pointed = root / "pointed"
            pointed.mkdir()
            (pointed / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
            self.assertEqual(_within_a_second(lambda: scan.main_checkout(pointed)), pointed)

    def test_an_oversized_commondir_is_not_a_linked_worktree(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            gitdir = root / "gitdir"
            gitdir.mkdir()
            (gitdir / "commondir").write_bytes(b"../..\n" + b"x" * (scan._METADATA_CAP + 1))
            repo = root / "garden-wt"
            repo.mkdir()
            (repo / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
            self.assertEqual(_within_a_second(lambda: scan.main_checkout(repo)), repo)
            self.assertEqual(scan.repo_label(repo), g.display_path(repo, Path.home()))
