"""Byte caps on git stdout and stderr, plus the 0.5.4 audit fixes."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402

FLOOD = r"""
import os, sys, time
pid = os.fork()
if pid == 0:
    os.execvp("sleep", ["sleep", "60"])
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write(str(pid))
n = int(sys.argv[2])
which = sys.argv[3]
prefix = (
    b"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    b"\tme@x.com\t2020-01-01 00:00:00\tFLOOD-SUBJECT\n"
)
streams = []
if which in ("out", "both"):
    streams.append(sys.stdout.buffer)
if which in ("err", "both"):
    streams.append(sys.stderr.buffer)
for stream in streams:
    stream.write(prefix)
    stream.flush()
left = n
while left > 0:
    take = min(8192, left)
    blob = b"x" * take
    for stream in streams:
        stream.write(blob)
        stream.flush()
    left -= take
time.sleep(60)
"""

CAP = 4096
PAD = 300_000


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_output_cap", str(path))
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


def _dead(pid: int) -> bool:
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return True
    return False


def _flood(which: str, *, timeout: int = 3) -> tuple:
    with tempfile.TemporaryDirectory() as raw:
        pidfile = Path(raw) / "child"
        started = time.monotonic()
        code, stdout, failure = scan._run_cmd(
            [sys.executable, "-c", FLOOD, str(pidfile), str(PAD), which],
            timeout,
            stdout_cap=CAP,
            stderr_cap=CAP,
        )
        elapsed = time.monotonic() - started
        pid = int(pidfile.read_text(encoding="utf-8")) if pidfile.is_file() else 0
        dead = _dead(pid) if pid else False
        return code, stdout, failure, dict(scan._stream_bytes), dead, elapsed


class GitOutputCapTests(unittest.TestCase):
    def test_stdout_past_the_cap_is_dropped_and_the_group_dies(self):
        code, stdout, failure, counts, dead, _elapsed = _flood("out")
        self.assertIsNone(code)
        self.assertEqual(failure, "truncated")
        self.assertEqual(stdout, "")
        self.assertNotIn("FLOOD-SUBJECT", stdout)
        self.assertEqual(counts["stdout"], CAP)
        self.assertLessEqual(counts["stderr"], CAP)
        self.assertTrue(dead)

    def test_stderr_past_the_cap_is_dropped_and_the_group_dies(self):
        code, stdout, failure, counts, dead, _elapsed = _flood("err")
        self.assertIsNone(code)
        self.assertEqual(failure, "truncated")
        self.assertEqual(stdout, "")
        self.assertEqual(counts["stderr"], CAP)
        self.assertLessEqual(counts["stdout"], CAP)
        self.assertTrue(dead)

    def test_both_pipes_filling_does_not_deadlock(self):
        code, stdout, failure, counts, dead, elapsed = _flood("both")
        self.assertIsNone(code)
        self.assertEqual(failure, "truncated")
        self.assertEqual(stdout, "")
        self.assertLessEqual(counts["stdout"], CAP)
        self.assertLessEqual(counts["stderr"], CAP)
        self.assertTrue(counts["stdout"] == CAP or counts["stderr"] == CAP)
        self.assertLess(elapsed, 2)
        self.assertTrue(dead)

    def test_a_flooded_repo_does_not_hide_the_next_one(self):
        real = scan._run_cmd
        seen = {}

        def wrapped(cmd, timeout, **kwargs):
            if "log" in cmd and str(loud) in cmd:
                result = real(
                    [sys.executable, "-c", FLOOD, str(pidfile), str(PAD), "out"],
                    timeout,
                    stdout_cap=CAP,
                    stderr_cap=CAP,
                )
                seen["bytes"] = dict(scan._stream_bytes)
                seen["stdout"] = result[1]
                seen["failure"] = result[2]
                return result
            return real(cmd, timeout, **kwargs)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            loud = init_repo(root / "loud")
            commit_file(loud, "a.py", "LOUD-SUBJECT")
            quiet = init_repo(root / "quiet")
            commit_file(quiet, "b.py", "QUIET-SUBJECT")
            pidfile = root / "child"
            scan._scan_limits.clear()
            scan._run_cmd = wrapped
            try:
                settings = g.normalize_settings({
                    "authorEmails": ["me@x.com"],
                    "sources": {"git": True, "files": False},
                })
                probe = scan._git_probe(settings, [loud, quiet], date.today())
            finally:
                scan._run_cmd = real
            blob = json.dumps(list(probe.events))
            self.assertEqual(seen["failure"], "truncated")
            self.assertEqual(seen["stdout"], "")
            self.assertNotIn("FLOOD-SUBJECT", seen["stdout"])
            self.assertEqual(seen["bytes"]["stdout"], CAP)
            self.assertLessEqual(seen["bytes"]["stderr"], CAP)
            pid = int(pidfile.read_text(encoding="utf-8"))
            self.assertTrue(_dead(pid))
            self.assertIn("QUIET-SUBJECT", blob)
            self.assertNotIn("LOUD-SUBJECT", blob)
            self.assertNotIn("FLOOD-SUBJECT", blob)
            self.assertIn("git", scan._scan_limits)
            self.assertIsInstance(probe, g.ProbeFailed)

    def test_a_normal_git_log_is_not_truncated(self):
        self.assertEqual(scan._GIT_STDERR_CAP, 64 * 1024)
        self.assertGreaterEqual(scan._GIT_STDOUT_CAP, 8 * 1024 * 1024)
        self.assertEqual(scan._COMMAND_STDOUT_CAP, 64 * 1024)
        self.assertEqual(scan._JOURNAL_STDOUT_CAP, 1024 * 1024)
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "garden")
            commit_file(repo, "a.py", "NORMAL-SUBJECT")
            code, stdout, failure = scan._git_run(repo, scan._git_log_args("2000-01-01"))
            self.assertIsNone(failure)
            self.assertEqual(code, 0)
            self.assertIn("NORMAL-SUBJECT", stdout)
            self.assertLess(scan._stream_bytes["stdout"], scan._GIT_STDOUT_CAP)
            self.assertGreater(scan._stream_bytes["stdout"], 0)
            self.assertLess(scan._stream_bytes["stderr"], scan._GIT_STDERR_CAP)


class RepoCapTests(unittest.TestCase):
    def test_discovery_stops_at_the_repo_cap(self):
        saved_cap = scan._REPO_CAP
        saved_validate, saved_expand = g.validate_root, g.expand_root
        g.validate_root = lambda raw: True
        g.expand_root = lambda raw_root, home: Path(raw_root)
        scan._REPO_CAP = 1
        scan._scan_limits.clear()
        try:
            with tempfile.TemporaryDirectory() as raw:
                root = Path(raw)
                init_repo(root / "a")
                init_repo(root / "b")
                found = scan.discover_repos([str(root)])
        finally:
            scan._REPO_CAP = saved_cap
            g.validate_root, g.expand_root = saved_validate, saved_expand
        self.assertEqual(len(found), 1)
        self.assertIn("repos", scan._scan_limits)


class GitHelperTests(unittest.TestCase):
    def test_repo_helpers_and_command_env_do_not_run(self):
        keys = (
            "GIT_PAGER",
            "GIT_SSH",
            "GIT_SSH_COMMAND",
            "GIT_SSH_VARIANT",
            "GIT_ASKPASS",
            "GIT_EDITOR",
            "GIT_SEQUENCE_EDITOR",
            "GIT_EXTERNAL_DIFF",
        )
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            mark = root / "mark"
            script = root / "helper.sh"
            script.write_text(f"#!/bin/sh\necho ran >> {mark}\nexit 0\n", encoding="utf-8")
            script.chmod(0o755)
            repo = init_repo(root / "garden")
            commit_file(repo, "a.py", "HELPER-SUBJECT")
            for key in (
                "credential.helper",
                "core.sshCommand",
                "core.pager",
                "core.editor",
                "diff.evil.command",
                "diff.evil.textconv",
            ):
                git(repo, "config", key, str(script))
            (repo / ".gitattributes").write_text("*.py diff=evil\n", encoding="utf-8")
            (repo / "a.py").write_text("changed\n", encoding="utf-8")
            saved = {key: os.environ.get(key) for key in (*keys, "GIT_CONFIG_GLOBAL")}
            global_file = root / "global.gitconfig"
            global_file.write_text("", encoding="utf-8")
            os.environ["GIT_CONFIG_GLOBAL"] = str(global_file)
            for key in keys:
                os.environ[key] = str(script)
            try:
                child = scan._git_child_env()
                for key in keys:
                    self.assertNotIn(key, child)
                self.assertEqual(child.get("GIT_CONFIG_GLOBAL"), str(global_file))
                cmd = scan._git_argv(repo, ["status", "--porcelain"])
                for item in ("core.pager=", "core.editor=", "core.sshCommand=", "credential.helper="):
                    self.assertIn(item, cmd)
                    self.assertLess(cmd.index(item), cmd.index("-C"))
                self.assertIsNotNone(scan._worktree_status(repo))
                subject = scan._git(repo, ["log", "-1", "--format=%s"]).strip()
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertEqual(subject, "HELPER-SUBJECT")
            ran = mark.read_text(encoding="utf-8") if mark.exists() else ""
            self.assertEqual(ran, "")


if __name__ == "__main__":
    unittest.main()
