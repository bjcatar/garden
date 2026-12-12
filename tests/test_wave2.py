"""Wave 2 behavior: forget, weeks, worktree, identity, notes, checkout, permissions."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402

TODAY = date(2026, 10, 24)  # Saturday. This week starts Monday 2026-10-19.


def load_scan(name: str):
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout


def init_repo(path: Path, email: str = "me@x.com") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", email)
    git(path, "config", "user.name", "Me")
    return path


def file_event(day: str, slot: int, repo: str, path: str = "a.py") -> dict:
    return {"type": "file", "day": day, "slot": slot, "repo": repo, "path": path}


class ForgetTests(unittest.TestCase):
    def test_path_must_stay_under_a_configured_root(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            projects = home / "Projects"
            repo = projects / "garden"
            repo.mkdir(parents=True)
            outside = home / "Notes"
            outside.mkdir()
            link = projects / "escape"
            link.symlink_to(outside)
            roots = [str(projects)]
            self.assertEqual(g.path_under_roots("~/Projects/garden", roots, home), repo.resolve())
            self.assertEqual(g.path_under_roots(str(repo), roots, home), repo.resolve())
            self.assertIsNone(g.path_under_roots(str(outside), roots, home))
            self.assertIsNone(g.path_under_roots(str(link), roots, home))
            self.assertIsNone(g.path_under_roots(str(home), roots, home))
            self.assertIsNone(g.path_under_roots(str(projects) + "-evil", roots, home))
            self.assertIsNone(g.path_under_roots("", roots, home))

    def test_forget_drops_that_repos_events_and_leaves_the_mute(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            projects = home / "Projects"
            (projects / "garden").mkdir(parents=True)
            state = home / ".local" / "state" / "omarchy" / "garden"
            state.mkdir(parents=True)
            settings = {
                "roots": [str(projects)],
                "excludeRepos": ["~/Projects/garden"],
                "authorEmails": ["me@x.com"],
                "sources": {"files": False, "git": False, "agents": False},
            }
            settings_path = state / "settings.json"
            settings_path.write_text(json.dumps(settings) + "\n", encoding="utf-8")
            kept = {"type": "file", "day": "2026-10-24", "slot": 10, "repo": "~/Projects/other", "path": "b.py"}
            dropped = {"type": "file", "day": "2026-10-24", "slot": 11, "repo": "~/Projects/garden", "path": "a.py"}
            broken = "{not json"
            ledger = state / "ledger.jsonl"
            ledger.write_text(
                json.dumps(kept) + "\n" + broken + "\n" + json.dumps(dropped) + "\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["HOME"] = str(home)
            env.pop("GIT_DIR", None)
            env.pop("GIT_WORK_TREE", None)
            outside = subprocess.run(
                [sys.executable, str(BIN / "garden-scan"), "--forget", str(home / "Notes")],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(outside.returncode, 1, outside.stderr)
            self.assertEqual(ledger.read_text(encoding="utf-8"), json.dumps(kept) + "\n" + broken + "\n" + json.dumps(dropped) + "\n")
            proc = subprocess.run(
                [sys.executable, str(BIN / "garden-scan"), "--forget", "~/Projects/garden"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ok 1", proc.stdout)
            body = ledger.read_text(encoding="utf-8")
            self.assertIn("other", body)
            self.assertNotIn("garden", body)
            self.assertIn(broken, body)
            self.assertEqual(list(state.glob(".*")), [])
            self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
            saved = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["excludeRepos"], ["~/Projects/garden"])
            heatmap = json.loads((state / "heatmap.json").read_text(encoding="utf-8"))
            names = [project.get("name") for project in heatmap["activity"]["projects"]]
            self.assertIn("~/Projects/other", names)
            self.assertNotIn("~/Projects/garden", names)
            help_text = subprocess.run(
                [sys.executable, str(BIN / "garden-scan"), "--help"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertIn("Does not mute the repo.", help_text.stdout)
            self.assertIn("The next scan imports its git history again.", help_text.stdout)


class WeekNavigationTests(unittest.TestCase):
    def test_previous_week_stops_at_the_current_week(self):
        self.assertEqual(g.shown_week_start(TODAY), date(2026, 10, 19))
        self.assertEqual(g.shown_week_start(TODAY, date(2026, 10, 13)), date(2026, 10, 12))
        self.assertEqual(g.shown_week_start(TODAY, date(2026, 12, 1)), date(2026, 10, 19))
        events = [
            file_event("2026-10-13", 10, "garden", "old.py"),
            file_event("2026-10-24", 20, "garden", "new.py"),
        ]
        current = g.summarize_activity(events, TODAY)
        previous = g.summarize_activity(events, TODAY, week_of=date(2026, 10, 13))
        self.assertEqual(current["week"]["start"], "2026-10-19")
        self.assertEqual(previous["week"]["start"], "2026-10-12")
        self.assertEqual(previous["week"]["end"], "2026-10-18")
        self.assertIn("old.py", previous["week"]["markdown"])
        self.assertNotIn("new.py", previous["week"]["markdown"])
        self.assertIn("new.py", current["week"]["markdown"])
        self.assertNotIn("old.py", current["week"]["markdown"])
        self.assertEqual(previous["week"]["machineHours"], 0.5)
        future = g.summarize_activity(events, TODAY, week_of=date(2026, 12, 1))
        self.assertEqual(future["week"]["start"], current["week"]["start"])

    def test_cli_last_week_and_week_date_do_not_rescan_a_fresh_heatmap(self):
        scan = load_scan("garden_scan_wave_week")
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            state = home / ".local" / "state" / "omarchy" / "garden"
            state.mkdir(parents=True)
            events = [
                file_event("2026-10-13", 10, "garden", "old.py"),
                file_event("2026-10-24", 20, "garden", "new.py"),
            ]
            (state / "ledger.jsonl").write_text(
                "".join(json.dumps(event) + "\n" for event in events),
                encoding="utf-8",
            )
            week = g.summarize_activity(events, TODAY)["week"]
            snap = {
                "generatedAt": datetime.now().replace(microsecond=0).isoformat(timespec="seconds"),
                "range": {"start": "2026-01-01", "end": "2026-10-24"},
                "activity": {"week": week},
                "days": {},
                "repos": [],
            }
            heatmap = state / "heatmap.json"
            heatmap.write_text(json.dumps(snap) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env["HOME"] = str(home)
            env.pop("GIT_DIR", None)
            env.pop("GIT_WORK_TREE", None)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(BIN / "garden-scan"), *args],
                    capture_output=True, text=True, env=env, check=False,
                )

            stored = run("--week-md")
            self.assertEqual(stored.returncode, 0, stored.stderr)
            self.assertEqual(stored.stdout, week["markdown"])
            self.assertFalse((state / "state.json").exists())
            last = run("--week-md", "--last-week")
            self.assertEqual(last.returncode, 0, last.stderr)
            self.assertIn("2026-10-12 to 2026-10-18", last.stdout)
            self.assertIn("old.py", last.stdout)
            self.assertNotIn("new.py", last.stdout)
            self.assertFalse((state / "state.json").exists())
            chosen = run("--week-json", "--week", "2026-10-13")
            self.assertEqual(chosen.returncode, 0, chosen.stderr)
            summary = json.loads(chosen.stdout)
            self.assertEqual(summary["range"]["start"], "2026-10-12")
            self.assertEqual(summary["machineHours"], 0.5)
            clamped = run("--week-md", "--week", "2026-12-01")
            self.assertEqual(clamped.returncode, 0, clamped.stderr)
            self.assertIn("2026-10-19 to 2026-10-25", clamped.stdout)
            self.assertIn("new.py", clamped.stdout)
            bad = run("--week-md", "--week", "yesterday")
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(bad.stdout, "")
        self.assertIsNotNone(scan)

    def test_shift_week_in_the_panel_script(self):
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const api = Function(src + "\nreturn { shiftWeek };")();
const current = "2026-10-19";
const earliest = "2026-09-07";
if (api.shiftWeek(current, current, 1, earliest) !== current) throw new Error("next past current");
if (api.shiftWeek(current, current, -1, earliest) !== "2026-10-12") throw new Error("prev");
if (api.shiftWeek("2026-10-12", current, 1, earliest) !== current) throw new Error("forward");
if (api.shiftWeek("2026-09-07", current, -1, earliest) !== "2026-09-07") throw new Error("earliest");
"""
        proc = subprocess.run(
            ["node", "-e", script, str(ROOT / "Heatmap.js")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("function moveWeek", panel)
        self.assertIn("Heatmap.shiftWeek", panel)
        self.assertIn('text: "Previous"', panel)
        self.assertIn('text: "Next"', panel)
        self.assertIn("enabled: !root.weekAtCurrent", panel)


class WorktreeTests(unittest.TestCase):
    def test_resume_and_projects_name_the_branch_and_uncommitted_files(self):
        events = [file_event("2026-10-24", 28, "garden", "a.py")]
        activity = g.summarize_activity(events, TODAY)
        g.attach_left_off(activity, {"garden": ("feat/x", 4)})
        self.assertEqual(activity["projects"][0]["leftOff"], "garden · feat/x · 4 uncommitted")
        self.assertIn("garden · feat/x · 4 uncommitted", activity["week"]["resume"])
        self.assertIn("Last touched", activity["week"]["resume"])
        g.attach_left_off(activity, {"garden": ("main", 0)})
        self.assertEqual(activity["projects"][0]["leftOff"], "garden · main")
        self.assertNotIn("0 uncommitted", activity["week"]["resume"])
        quiet = g.summarize_activity(events, TODAY)
        g.attach_left_off(quiet, {})
        self.assertNotIn("leftOff", quiet["projects"][0])
        self.assertNotIn("uncommitted", quiet["week"]["resume"])
        self.assertNotIn("feat/x", quiet["week"]["resume"])
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("modelData.leftOff", panel)

    def test_status_uses_argv_and_skips_a_failed_repo(self):
        scan = load_scan("garden_scan_wave_worktree")
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "garden")
            git(repo, "checkout", "-q", "-b", "feat/x")
            (repo / "a.py").write_text("a\n", encoding="utf-8")
            git(repo, "add", "a.py")
            git(repo, "commit", "-m", "start")
            (repo / "a.py").write_text("changed\n", encoding="utf-8")
            (repo / "b.py").write_text("b\n", encoding="utf-8")
            (repo / "c.py").write_text("c\n", encoding="utf-8")
            (repo / "d.py").write_text("d\n", encoding="utf-8")
            calls = []
            real = subprocess.Popen

            def capture(cmd, **kwargs):
                calls.append((cmd, kwargs.get("shell", False)))
                return real(cmd, **kwargs)

            subprocess.Popen = capture
            try:
                status = scan._worktree_status(repo)
                missing = scan._worktree_status(Path(raw) / "absent")
            finally:
                subprocess.Popen = real
        self.assertEqual(status, ("feat/x", 4))
        self.assertIsNone(missing)
        self.assertGreaterEqual(len(calls), 2)
        saw_repo = False
        for cmd, shell in calls:
            self.assertIsInstance(cmd, list)
            self.assertFalse(shell)
            self.assertEqual(cmd[0], "git")
            self.assertIn("core.fsmonitor=", cmd)
            self.assertIn("core.hooksPath=/dev/null", cmd)
            self.assertLess(cmd.index("core.fsmonitor="), cmd.index("-C"))
            self.assertLess(cmd.index("core.hooksPath=/dev/null"), cmd.index("-C"))
            self.assertNotIn("fetch", cmd)
            self.assertNotIn("pull", cmd)
            if str(repo) in cmd:
                saw_repo = True
        self.assertTrue(saw_repo)


class IdentityTests(unittest.TestCase):
    def test_repo_emails_and_ignore_subject_round_trip(self):
        base = g.normalize_settings({"authorEmails": ["home@x.com"], "excludeRepos": ["kept"]})
        updated = g.apply_repo_emails(base, "~/Projects/garden", ["work@x.com", "work@x.com", "nope"])
        self.assertEqual(updated["repoEmails"]["~/Projects/garden"], ["work@x.com"])
        self.assertEqual(updated["excludeRepos"], ["kept"])
        self.assertEqual(base.get("repoEmails"), {})
        cleared = g.apply_repo_emails(updated, "~/Projects/garden", [])
        self.assertNotIn("~/Projects/garden", cleared["repoEmails"])
        patterned = g.apply_ignore_subject(updated, r"^wip")
        self.assertEqual(patterned["ignoreSubject"], "^wip")
        self.assertEqual(updated["ignoreSubject"], g.DEFAULT_IGNORE_SUBJECT)
        stored = g.normalize_settings(patterned)
        self.assertEqual(stored["repoEmails"]["~/Projects/garden"], ["work@x.com"])
        sheet = g.settings_sheet(stored, [], {"version": "0.3.2"}, home=Path("/tmp"))
        self.assertEqual(sheet["repoEmails"], [{"repo": "~/Projects/garden", "emails": ["work@x.com"]}])
        self.assertEqual(sheet["subject"]["pattern"], "^wip")

    def test_repo_email_counts_only_that_repo(self):
        scan = load_scan("garden_scan_wave_identity")
        with tempfile.TemporaryDirectory() as raw:
            work = init_repo(Path(raw) / "work", email="work@x.com")
            other = init_repo(Path(raw) / "other", email="work@x.com")
            for repo in (work, other):
                (repo / "a.py").write_text("x\n", encoding="utf-8")
                git(repo, "add", "a.py")
                git(repo, "commit", "-m", "local")
            settings = g.normalize_settings({
                "authorEmails": ["home@x.com"],
                "repoEmails": {scan.repo_label(work): ["work@x.com"]},
                "sources": {"git": True},
            })
            real = scan._git_config

            def fake(repo_arg, key):
                if repo_arg is None and key == "user.email":
                    return "global@x.com"
                return real(repo_arg, key)

            scan._git_config = fake
            try:
                counted = scan._git_probe(settings, [work], date.today())
                skipped = scan._git_probe(settings, [other], date.today())
            finally:
                scan._git_config = real
        self.assertTrue(counted.events)
        self.assertEqual(skipped.events, ())

    def test_cli_saves_repo_emails_and_ignore_subject(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            state = home / ".local" / "state" / "omarchy" / "garden"
            state.mkdir(parents=True)
            (state / "settings.json").write_text(json.dumps({
                "roots": [],
                "excludeRepos": ["muted"],
                "authorEmails": ["home@x.com"],
            }) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env["HOME"] = str(home)
            env.pop("GIT_DIR", None)
            env.pop("GIT_WORK_TREE", None)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(BIN / "garden-scan"), *args],
                    capture_output=True, text=True, env=env, check=False,
                )

            saved = run("--set-repo-emails", "~/Projects/garden", "work@x.com")
            self.assertEqual(saved.returncode, 0, saved.stderr)
            body = json.loads(saved.stdout)
            self.assertEqual(body["repoEmails"][0]["emails"], ["work@x.com"])
            patterned = run("--set-ignore", "^wip")
            self.assertEqual(patterned.returncode, 0, patterned.stderr)
            disk = json.loads((state / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(disk["repoEmails"]["~/Projects/garden"], ["work@x.com"])
            self.assertEqual(disk["ignoreSubject"], "^wip")
            self.assertEqual(disk["excludeRepos"], ["muted"])
            rejected = run("--set-ignore", "[")
            self.assertEqual(rejected.returncode, 1)
            disk = json.loads((state / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(disk["ignoreSubject"], "^wip")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("--set-repo-emails", panel)
        self.assertIn("--set-ignore", panel)


class NotesTests(unittest.TestCase):
    def test_a_note_fills_the_section_and_a_blank_week_stays_blank(self):
        week = g.summarize_activity([], TODAY)["week"]
        self.assertTrue(week["markdown"].endswith("## Note\n\n"))
        self.assertIn("a blank Note", week["copyHint"])
        self.assertNotIn("note", week)
        filled = g.apply_week_note(week, "shipped the scanner")
        self.assertIn("## Note\n\nshipped the scanner\n", filled["markdown"])
        self.assertIn("a note", filled["copyHint"])
        self.assertNotIn("a blank Note", filled["copyHint"])
        cleared = g.apply_week_note(filled, "  ")
        self.assertTrue(cleared["markdown"].endswith("## Note\n\n"))
        self.assertNotIn("shipped", cleared["markdown"])
        self.assertIn("a blank Note", cleared["copyHint"])
        notes = g.normalize_notes({
            "weeks": {"2026-10-19": " week ", "nope": "x", "2026-13-40": "bad"},
            "days": {"2026-10-24": " day "},
        })
        self.assertEqual(notes["weeks"], {"2026-10-19": "week"})
        self.assertEqual(notes["days"], {"2026-10-24": "day"})
        self.assertEqual(g.note_week_key(date(2026, 10, 21)), "2026-10-19")

    def test_notes_file_is_private_and_keyed_by_day_and_week(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            state = home / ".local" / "state" / "omarchy" / "garden"
            state.mkdir(parents=True)
            week = g.summarize_activity([file_event("2026-10-24", 20, "garden")], TODAY)["week"]
            snap = {
                "generatedAt": datetime.now().replace(microsecond=0).isoformat(timespec="seconds"),
                "range": {"start": "2026-01-01", "end": "2026-10-24"},
                "activity": {"week": week, "earlier": {}},
                "days": {},
            }
            (state / "heatmap.json").write_text(json.dumps(snap) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env["HOME"] = str(home)
            env.pop("GIT_DIR", None)
            env.pop("GIT_WORK_TREE", None)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(BIN / "garden-scan"), *args],
                    capture_output=True, text=True, env=env, check=False,
                )

            week_note = run("--set-week-note", "2026-10-21", "shipped the scanner")
            self.assertEqual(week_note.returncode, 0, week_note.stderr)
            day_note = run("--set-day-note", "2026-10-24", "pairing")
            self.assertEqual(day_note.returncode, 0, day_note.stderr)
            path = state / "notes.json"
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            notes = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(notes["weeks"]["2026-10-19"], "shipped the scanner")
            self.assertEqual(notes["days"]["2026-10-24"], "pairing")
            self.assertNotIn("2026-10-21", notes["weeks"])
            printed = run("--week-md")
            self.assertEqual(printed.returncode, 0, printed.stderr)
            self.assertIn("shipped the scanner", printed.stdout)
            self.assertNotIn("pairing", printed.stdout)
            stored = json.loads((state / "heatmap.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["dayNotes"]["2026-10-24"], "pairing")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("--set-week-note", panel)
        self.assertIn("--set-day-note", panel)
        self.assertIn("Note for this week", panel)
        self.assertIn("Note for this day", panel)


class CheckoutTests(unittest.TestCase):
    def test_checkout_slot_is_tagged_and_fifteen_files_stay_counted(self):
        scan = load_scan("garden_scan_wave_checkout")
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "garden")
            (repo / "a.py").write_text("a\n", encoding="utf-8")
            git(repo, "add", "a.py")
            git(repo, "commit", "-m", "start")
            git(repo, "checkout", "-q", "-b", "feat/x")
            marks = scan._reflog_marks({"sources": {"git": True}, "excludeRepos": []}, [repo])
        actions = {action for action in marks.values()}
        self.assertIn("checkout", actions)
        label, day, slot = next(key for key, action in marks.items() if action == "checkout")
        events = [
            {"type": "file", "day": day, "slot": slot, "repo": label, "path": f"{index}.py"}
            for index in range(15)
        ]
        self.assertEqual(len(g.retain_events(events)), 15)
        when = date.fromisoformat(day)
        covered = g.cover_days(events, g.parse_scan_state(None), when, when, marks)
        row = covered[day]
        self.assertEqual(row.files, 15)
        self.assertEqual(row.observed_slots, 1)
        self.assertEqual(row.by_slot[str(slot)]["move"], "checkout")
        self.assertEqual(row.by_slot[str(slot)]["file"], 15)
        self.assertIn("checkout", row.label)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("info.move", panel)


class StatePermissionTests(unittest.TestCase):
    def test_scan_tightens_existing_state_files(self):
        scan = load_scan("garden_scan_wave_perms")
        with tempfile.TemporaryDirectory() as raw:
            state = Path(raw) / "garden"
            state.mkdir()
            os.chmod(state, 0o755)
            settings = state / "settings.json"
            week = state / "this-week.md"
            settings.write_text(json.dumps({
                "roots": [],
                "authorEmails": ["dev@example.com"],
                "sources": {"files": False, "git": False, "agents": False},
            }) + "\n", encoding="utf-8")
            week.write_text("# This week\n\n", encoding="utf-8")
            os.chmod(settings, 0o644)
            os.chmod(week, 0o644)
            scan.STATE_DIR = state
            scan.SETTINGS_PATH = settings
            scan.HEATMAP_PATH = state / "heatmap.json"
            scan.STATE_PATH = state / "state.json"
            scan.LEDGER_PATH = state / "ledger.jsonl"
            scan.LOCK_PATH = state / "scan.lock"
            scan.timer_enabled = lambda: False
            scan.scan()
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(settings.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(week.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(scan.HEATMAP_PATH.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(scan.STATE_PATH.stat().st_mode), 0o600)

    def test_git_receives_the_path_as_one_argument(self):
        scan = load_scan("garden_scan_wave_argv")
        seen = {}

        class _Done:
            returncode = 1

            def __init__(self):
                out_r, out_w = os.pipe()
                err_r, err_w = os.pipe()
                os.close(out_w)
                os.close(err_w)
                self.stdout = os.fdopen(out_r, "rb", buffering=0)
                self.stderr = os.fdopen(err_r, "rb", buffering=0)
                self.stdin = None
                self.pid = 1 << 22

            def wait(self, timeout=None):
                return self.returncode

        def capture(cmd, **kwargs):
            seen["cmd"] = list(cmd)
            seen["shell"] = kwargs.get("shell", False)
            return _Done()

        real = subprocess.Popen
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw) / "my repo; rm -rf x"
            (repo / ".git").mkdir(parents=True)
            subprocess.Popen = capture
            try:
                scan._git_run(repo, ["status", "--porcelain"], timeout=3)
            finally:
                subprocess.Popen = real
            self.assertIsInstance(seen["cmd"], list)
            self.assertFalse(seen["shell"])
            self.assertIn("core.fsmonitor=", seen["cmd"])
            self.assertIn("core.hooksPath=/dev/null", seen["cmd"])
            self.assertLess(seen["cmd"].index("core.fsmonitor="), seen["cmd"].index("-C"))
            self.assertEqual(
                seen["cmd"][seen["cmd"].index("-C"):],
                ["-C", str(repo), "status", "--porcelain"],
            )


class CoverageHealthTests(unittest.TestCase):
    def test_year_view_shows_scan_status_without_a_second_failure_line(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        year = panel.split('visible: root.panelView === "year" && !root.settingsOpen', 1)[1]
        self.assertIn("root.scanStatusLine()", year[:400])
        failure = panel.split('"Files failed in "', 1)[0].rsplit("visible:", 1)[-1]
        self.assertIn('root.panelView !== "year"', failure)

    def test_resume_copy_follows_the_week_on_screen(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        resume = panel.split("function copyResume()", 1)[1].split("function weekDayColor", 1)[0]
        self.assertIn("root.shownWeek", resume)
        self.assertIn(".resume", resume)
        self.assertNotIn("weekReport", resume)
        week = panel.split("function copyWeek()", 1)[1].split("function copyResume()", 1)[0]
        self.assertIn("root.shownWeek", week)
        snapshot = panel.split("function applySnapshot(", 1)[1].split("function scanBin(", 1)[0]
        self.assertIn("root.shownWeek.resume", snapshot)
        self.assertNotIn("weekReport.resume", snapshot)
        self.assertIn('root.copyWeek()', panel)

    def test_qml_has_no_unqualified_theme_color(self):
        import re
        bare = re.compile(r"(?<![.\w$])Color\.(?:background|foreground|accent)\b")
        for path in (ROOT / "Panel.qml", ROOT / "BarWidget.qml"):
            self.assertIsNone(bare.search(path.read_text(encoding="utf-8")), path.name)


if __name__ == "__main__":
    unittest.main()
