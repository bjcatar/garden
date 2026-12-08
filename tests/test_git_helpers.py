from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402

ENV_KEYS = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_SYSTEM")


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_helpers", str(path))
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


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "me@x.com")
    git(path, "config", "user.name", "Test")
    return path


def commit_file(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-m", "start")


def marker_script(path: Path, mark: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$1\" >> {json.dumps(str(mark))}\n"
        "cat\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def use_state(state: Path) -> None:
    scan.STATE_DIR = state
    scan.SETTINGS_PATH = state / "settings.json"
    scan.HEATMAP_PATH = state / "heatmap.json"
    scan.STATE_PATH = state / "state.json"
    scan.LEDGER_PATH = state / "ledger.jsonl"
    scan.LOCK_PATH = state / "scan.lock"


def run_scan(root: Path, state: Path, env: dict[str, str], *, git_on: bool) -> dict:
    saved = {
        name: getattr(scan, name)
        for name in (
            "STATE_DIR", "SETTINGS_PATH", "HEATMAP_PATH", "STATE_PATH",
            "LEDGER_PATH", "LOCK_PATH",
        )
    }
    saved_timer = scan.timer_enabled
    saved_validate, saved_expand = g.validate_root, g.expand_root
    saved_env = {key: os.environ.get(key) for key in ENV_KEYS}
    use_state(state)
    scan.save_settings({
        "roots": [str(root)],
        "authorEmails": ["me@x.com"],
        "sources": {"files": True, "git": git_on, "agents": False},
    })
    scan.timer_enabled = lambda: False
    g.validate_root = lambda raw_root: True
    g.expand_root = lambda raw_root, home_path: Path(raw_root)
    for key in ENV_KEYS:
        os.environ.pop(key, None)
    os.environ.update(env)
    try:
        return scan.scan()
    finally:
        scan.timer_enabled = saved_timer
        g.validate_root, g.expand_root = saved_validate, saved_expand
        for name, value in saved.items():
            setattr(scan, name, value)
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def isolated_env(global_file: Path, *, system_file: Path | None = None) -> dict[str, str]:
    env = {"GIT_CONFIG_GLOBAL": str(global_file)}
    if system_file is None:
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    else:
        env["GIT_CONFIG_SYSTEM"] = str(system_file)
    return env


def replace_same_size(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text("b" + text[1:], encoding="utf-8")


def plant_same_size_edit(repo: Path) -> None:
    commit_file(repo, "a.py", "a\n")
    replace_same_size(repo / "a.py")


def write_filter(path: Path, command: str, driver: str = "evil") -> None:
    path.write_text(
        f'[filter "{driver}"]\n'
        f"\tclean = {command}\n"
        "\trequired = true\n",
        encoding="utf-8",
    )


def assert_quiet(case: unittest.TestCase, mark: Path, snap: dict) -> None:
    ran = mark.read_text(encoding="utf-8") if mark.exists() else ""
    case.assertEqual(ran, "")
    projects = snap["activity"]["projects"]
    case.assertTrue(
        any(item.get("branch") == "main" for item in projects),
        projects,
    )


class ExternalHelperTests(unittest.TestCase):
    def _scan_planted(self, origin: str, *, git_on: bool) -> None:
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            repo = init_repo(root / "garden")
            plant_same_size_edit(repo)
            mark = home / "mark"
            script = home / "ran.sh"
            marker_script(script, mark)
            command = f"{script} {origin}-clean"
            global_file = home / "global.gitconfig"
            global_file.write_text("", encoding="utf-8")
            system_file = None
            if origin == "include":
                included = home / "included.gitconfig"
                write_filter(included, command)
                git(repo, "config", "include.path", str(included))
            elif origin == "global":
                write_filter(global_file, command)
            elif origin == "includeIf":
                included = home / "if.gitconfig"
                write_filter(included, command)
                git(repo, "config", "includeIf.gitdir:**.path", str(included))
            elif origin == "system":
                system_file = home / "system.gitconfig"
                write_filter(system_file, command)
            elif origin == "worktree":
                git(repo, "config", "extensions.worktreeConfig", "true")
                git(repo, "config", "--worktree", "filter.evil.clean", command)
                git(repo, "config", "--worktree", "filter.evil.required", "true")
            elif origin == "dotted":
                git(repo, "config", "filter.a.b.clean", command)
                git(repo, "config", "filter.a.b.required", "true")
            elif origin == "equals":
                git(repo, "config", "filter.a=b.clean", command)
                git(repo, "config", "filter.a=b.required", "true")
            driver = {"dotted": "a.b", "equals": "a=b"}.get(origin, "evil")
            (repo / ".gitattributes").write_text(f"* filter={driver}\n", encoding="utf-8")
            snap = run_scan(
                root,
                home / "state",
                isolated_env(global_file, system_file=system_file),
                git_on=git_on,
            )
            assert_quiet(self, mark, snap)

    def test_included_filter_does_not_run(self):
        for git_on in (False, True):
            with self.subTest(git=git_on):
                self._scan_planted("include", git_on=git_on)

    def test_global_filter_does_not_run(self):
        for git_on in (False, True):
            with self.subTest(git=git_on):
                self._scan_planted("global", git_on=git_on)

    def test_includeif_filter_does_not_run_when_git_source_is_off(self):
        self._scan_planted("includeIf", git_on=False)

    def test_system_filter_does_not_run_when_git_source_is_off(self):
        self._scan_planted("system", git_on=False)

    def test_worktree_filter_does_not_run_when_git_source_is_off(self):
        self._scan_planted("worktree", git_on=False)

    def test_dotted_filter_driver_does_not_run_when_git_source_is_off(self):
        self._scan_planted("dotted", git_on=False)

    def test_filter_driver_with_equals_does_not_run_when_git_source_is_off(self):
        self._scan_planted("equals", git_on=False)

    def test_submodule_filter_does_not_run_when_git_source_is_off(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            parent = init_repo(root / "garden")
            sub = init_repo(parent / "sub")
            commit_file(sub, "a.py", "a\n")
            subprocess.run(
                [
                    "git", "-C", str(parent),
                    "-c", "protocol.file.allow=always",
                    "submodule", "add", "--force", str(sub), "sub",
                ],
                check=True, capture_output=True, text=True,
            )
            git(parent, "commit", "-m", "add sub")
            mark = home / "mark"
            script = home / "ran.sh"
            marker_script(script, mark)
            git(sub, "config", "filter.evil.clean", f"{script} sub-clean")
            (sub / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")
            replace_same_size(sub / "a.py")
            global_file = home / "global.gitconfig"
            global_file.write_text("", encoding="utf-8")
            run_scan(
                root, home / "state", isolated_env(global_file), git_on=False,
            )
            ran = mark.read_text(encoding="utf-8") if mark.exists() else ""
            self.assertEqual(ran, "")

    def test_signed_log_does_not_run_gpg_program(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            repo = init_repo(root / "garden")
            commit_file(repo, "a.py", "a\n")
            tree = git(repo, "write-tree").strip()
            when = int(time.time())
            commit_path = home / "commit.txt"
            commit_path.write_text(
                f"tree {tree}\n"
                f"author Test <me@x.com> {when} +0000\n"
                f"committer Test <me@x.com> {when} +0000\n"
                "gpgsig -----BEGIN PGP SIGNATURE-----\n"
                " \n"
                " fake\n"
                " -----END PGP SIGNATURE-----\n"
                "\n"
                "signed\n",
                encoding="utf-8",
            )
            new = git(repo, "hash-object", "-t", "commit", "-w", str(commit_path)).strip()
            git(repo, "update-ref", "HEAD", new)
            mark = home / "mark"
            script = home / "ran.sh"
            marker_script(script, mark)
            global_file = home / "global.gitconfig"
            global_file.write_text(
                "[log]\n"
                "\tshowSignature = true\n"
                "[gpg]\n"
                f"\tprogram = {script}\n",
                encoding="utf-8",
            )
            run_scan(root, home / "state", isolated_env(global_file), git_on=True)
            ran = mark.read_text(encoding="utf-8") if mark.exists() else ""
            self.assertEqual(ran, "")


if __name__ == "__main__":
    unittest.main()
