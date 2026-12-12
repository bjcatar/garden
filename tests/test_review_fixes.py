"""Behavior the privacy review required from the scanner. Temp dirs only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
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
    loader = importlib.machinery.SourceFileLoader("garden_scan_review", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


scan = load_scan()


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout


def init_repo(path: Path, email: str = "me@x.com") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", email)
    git(path, "config", "user.name", "Test")
    return path


class HeatmapMuteTests(unittest.TestCase):
    def test_muted_repo_leaves_the_year_the_week_and_the_totals(self):
        today = date.today().isoformat()
        events = [
            {"type": "file", "day": today, "slot": 10, "repo": "~/Projects/secret", "path": "a.py"},
            {"type": "file", "day": today, "slot": 12, "repo": "~/Projects/garden", "path": "b.py"},
            {"type": "git", "day": today, "slot": 14, "hash": "abc", "repo": "~/Projects/secret", "subject": "quiet"},
        ]
        scan.timer_enabled = lambda: False
        snap = scan.build_heatmap(
            {"roots": [], "excludeRepos": ["~/Projects/secret"], "sources": {}, "slotMinutes": 30},
            {},
            [],
            events,
        )
        day = snap["days"][today]
        self.assertEqual(day["observedSlots"], 1)
        self.assertEqual(day["observedSlotIndexes"], [12])
        self.assertNotIn(10, day["slotIndexes"])
        self.assertEqual(snap["totalSlots"], 1)
        self.assertEqual(snap["activeDays"], 1)
        self.assertEqual([row["name"] for row in snap["activity"]["projects"]], ["~/Projects/garden"])
        note = snap["activity"]["week"]["markdown"]
        self.assertNotIn("secret", note)
        self.assertNotIn("secret", snap["activity"]["week"]["resume"])
        self.assertIn("garden", note)

    def test_git_only_slots_do_not_count_as_observed_totals(self):
        today = date.today().isoformat()
        events = [{
            "type": "git", "day": today, "slot": 10, "hash": "abc",
            "repo": "~/Projects/garden", "subject": "edit",
        }]
        scan.timer_enabled = lambda: False
        snap = scan.build_heatmap(
            {"roots": [], "excludeRepos": [], "sources": {}, "slotMinutes": 30},
            {},
            [],
            events,
        )
        day = snap["days"][today]
        self.assertEqual(day["slots"], 1)
        self.assertEqual(day["slotIndexes"], [10])
        self.assertEqual(day["observedSlots"], 0)
        self.assertEqual(day["observedSlotIndexes"], [])
        self.assertEqual(snap["totalSlots"], 0)
        self.assertEqual(snap["activeDays"], 0)


def use_state(state: Path) -> None:
    scan.STATE_DIR = state
    scan.SETTINGS_PATH = state / "settings.json"
    scan.HEATMAP_PATH = state / "heatmap.json"
    scan.STATE_PATH = state / "state.json"
    scan.LEDGER_PATH = state / "ledger.jsonl"
    scan.LOCK_PATH = state / "scan.lock"


class FileProbeTests(unittest.TestCase):
    def test_one_repo_ls_files_failure_keeps_the_other_and_names_the_path(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            good = init_repo(root / "good")
            bad = init_repo(root / "bad")
            (good / "a.py").write_text("a\n", encoding="utf-8")
            (bad / "b.py").write_text("b\n", encoding="utf-8")
            stamp = time.time() - 30
            os.utime(good / "a.py", (stamp, stamp))
            os.utime(bad / "b.py", (stamp, stamp))
            state = home / "garden"
            saved = {
                name: getattr(scan, name)
                for name in ("STATE_DIR", "SETTINGS_PATH", "HEATMAP_PATH", "STATE_PATH", "LEDGER_PATH", "LOCK_PATH")
            }
            saved_git = scan._git_run
            saved_timer = scan.timer_enabled
            saved_validate, saved_expand = g.validate_root, g.expand_root
            use_state(state)
            scan.save_settings({
                "roots": [str(root)],
                "authorEmails": ["me@x.com"],
                "sources": {"files": True, "git": False, "agents": False},
            })
            real = scan._git_run

            def wrapped(repo, args, timeout=20):
                if wrapped.fail and Path(repo) == bad and args and args[0] == "ls-files":
                    return 1, "", None
                return real(repo, args, timeout)

            wrapped.fail = True
            scan._git_run = wrapped
            scan.timer_enabled = lambda: False
            g.validate_root = lambda raw_root: True
            g.expand_root = lambda raw_root, home_path: Path(raw_root)
            try:
                scan.scan()
                first = scan.LEDGER_PATH.read_text(encoding="utf-8")
                stored = g.parse_scan_state(json.loads(scan.STATE_PATH.read_text(encoding="utf-8")))
                self.assertIn("a.py", first)
                self.assertNotIn("b.py", first)
                self.assertGreater(stored.file_cursor, stamp)
                self.assertEqual(stored.file_failures, (scan.repo_label(bad),))
                self.assertIn(
                    f"Files failed in {scan.repo_label(bad)}.",
                    g.scan_status_text(stored, False),
                )
                kept = "".join(line for line in first.splitlines(True) if "a.py" not in line)
                scan.LEDGER_PATH.write_text(kept, encoding="utf-8")
                wrapped.fail = False
                scan.scan()
                second = scan.LEDGER_PATH.read_text(encoding="utf-8")
            finally:
                scan._git_run = saved_git
                scan.timer_enabled = saved_timer
                g.validate_root, g.expand_root = saved_validate, saved_expand
                for name, value in saved.items():
                    setattr(scan, name, value)
        self.assertIn("b.py", second)
        self.assertNotIn("a.py", second)

    def test_every_failed_root_does_not_advance_the_cursor(self):
        now = datetime(2026, 10, 20, 15, 0).timestamp()
        plan = g.plan_scan(
            g.parse_scan_state(None), [],
            g.ProbeFailed(events=(), paths=("~/Projects/bad",)),
            g.ProbeOff(), g.ProbeOff(),
            now, datetime(2026, 10, 20, 0, 0).timestamp(),
        )
        self.assertEqual(plan.state.file_cursor, 0)
        self.assertEqual(plan.state.file_failures, ("~/Projects/bad",))
        text = g.scan_status_text(plan.state, True)
        self.assertIn("Files failed in ~/Projects/bad.", text)
        self.assertIn("No successful file scan yet.", text)

    def test_unreadable_tree_fails_that_root(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "tree"
            root.mkdir()
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            secret = root / "secret"
            secret.mkdir()
            (secret / "hid.py").write_text("x\n", encoding="utf-8")
            os.chmod(secret, 0)
            try:
                failures: list[str] = []
                events = scan.file_events_dir(root, 0, failures=failures)
                self.assertTrue(any(event["path"].endswith("app.py") for event in events))
                self.assertFalse(any("hid.py" in event["path"] for event in events))
                self.assertTrue(any(path.endswith("secret") for path in failures))
                orig_validate, orig_expand = g.validate_root, g.expand_root
                g.validate_root = lambda raw_root: True
                g.expand_root = lambda raw_root, home: Path(raw_root)
                try:
                    probe = scan._file_probe(
                        {"roots": [str(root)], "sources": {"files": True}, "excludeRepos": []},
                        [],
                        g.parse_scan_state(None),
                        0,
                    )
                finally:
                    g.validate_root = orig_validate
                    g.expand_root = orig_expand
                self.assertIsInstance(probe, g.ProbeFailed)
                self.assertTrue(any(path.endswith("secret") for path in probe.paths))
            finally:
                os.chmod(secret, 0o700)

    def test_tracked_skip_dir_and_symlink_do_not_count(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "work")
            (repo / "src.py").write_text("y\n", encoding="utf-8")
            (repo / "dist").mkdir()
            (repo / "dist" / "built.js").write_text("x\n", encoding="utf-8")
            (repo / "link.py").symlink_to("src.py")
            git(repo, "add", "-f", "src.py", "dist/built.js", "link.py")
            git(repo, "commit", "-m", "assets")
            events = scan.file_events(repo, 0)
        paths = {event["path"] for event in events}
        self.assertIn("src.py", paths)
        self.assertNotIn("dist/built.js", paths)
        self.assertNotIn("link.py", paths)


class StateFileTests(unittest.TestCase):
    def test_state_files_are_private_and_tempfiles_are_unique(self):
        with tempfile.TemporaryDirectory() as raw:
            state = Path(raw) / "garden"
            scan.STATE_DIR = state
            scan.LEDGER_PATH = state / "ledger.jsonl"
            scan.LOCK_PATH = state / "scan.lock"
            target = state / "settings.json"
            names: list[str] = []
            real = os.replace

            def capture(src, dst):
                names.append(os.path.basename(src))
                return real(src, dst)

            os.replace = capture
            try:
                scan.atomic_replace(target, "one\n")
                scan.atomic_replace(target, "two\n")
            finally:
                os.replace = real
            self.assertEqual(target.read_text(encoding="utf-8"), "two\n")
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(len(names), 2)
            self.assertNotEqual(names[0], names[1])
            self.assertNotEqual(names[0], ".settings.json.tmp")
            self.assertEqual(list(state.glob(".*")), [])
            scan.append_ledger([{"type": "file", "day": "2026-11-28", "slot": 1, "repo": "g", "path": "a.py"}])
            self.assertEqual(stat.S_IMODE(scan.LEDGER_PATH.stat().st_mode), 0o600)
            scan.with_lock(lambda: None)
            self.assertEqual(stat.S_IMODE(scan.LOCK_PATH.stat().st_mode), 0o600)

    def test_private_modes_hold_when_umask_is_open(self):
        previous = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as raw:
                state = Path(raw) / "garden"
                self._use_state(state)
                scan.atomic_replace(state / "settings.json", "one\n")
                scan.append_ledger([{"type": "file", "day": "2026-11-28", "slot": 1, "repo": "g", "path": "a.py"}])
                scan.with_lock(lambda: None)
                self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((state / "settings.json").stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(scan.LEDGER_PATH.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(scan.LOCK_PATH.stat().st_mode), 0o600)
        finally:
            os.umask(previous)

    def test_symlink_state_is_not_a_write_target(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            outside = base / "outside"
            outside.mkdir()
            secret = outside / "secret"
            secret.write_text("keep\n", encoding="utf-8")
            os.chmod(secret, 0o644)
            link = base / "garden"
            link.symlink_to(outside, target_is_directory=True)
            self._use_state(link)
            with self.assertRaises(OSError):
                scan.atomic_replace(link / "settings.json", "nope\n")
            self.assertEqual(secret.read_text(encoding="utf-8"), "keep\n")
            self.assertEqual(list(outside.iterdir()), [secret])
            self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o644)

            parent = base / "via"
            parent.symlink_to(outside, target_is_directory=True)
            nested = parent / "garden"
            self._use_state(nested)
            with self.assertRaises(OSError):
                scan._private_dir(nested)
            self.assertFalse((outside / "garden").exists())

            state = base / "real"
            state.mkdir()
            self._use_state(state)
            ledger = state / "ledger.jsonl"
            ledger.symlink_to(secret)
            with self.assertRaises(OSError):
                scan.append_ledger([{"type": "file", "day": "2026-11-28", "slot": 1, "repo": "g", "path": "a.py"}])
            self.assertEqual(secret.read_text(encoding="utf-8"), "keep\n")
            notes = state / "notes.json"
            notes.symlink_to(secret)
            scan.atomic_replace(notes, "{}\n")
            self.assertEqual(secret.read_text(encoding="utf-8"), "keep\n")
            self.assertFalse(notes.is_symlink())
            self.assertEqual(notes.read_text(encoding="utf-8"), "{}\n")
            heatmap = state / "heatmap.json"
            heatmap.symlink_to(secret)
            scan.tighten_state_files()
            self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o644)

    def test_git_listing_cannot_leave_the_repo(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo = root / "repo"
            repo.mkdir()
            (repo / "src.py").write_text("x\n", encoding="utf-8")
            outside = root / "outside.py"
            outside.write_text("y\n", encoding="utf-8")
            listing = "../outside.py\0src.py\0/etc/passwd\0foo/../../outside.py\0"
            events = scan._parse_file_listing(listing, repo, 0)
            self.assertEqual({event["path"] for event in events}, {"src.py"})

    def _use_state(self, state: Path) -> None:
        scan.STATE_DIR = state
        scan.SETTINGS_PATH = state / "settings.json"
        scan.HEATMAP_PATH = state / "heatmap.json"
        scan.STATE_PATH = state / "state.json"
        scan.LEDGER_PATH = state / "ledger.jsonl"
        scan.LOCK_PATH = state / "scan.lock"


class AgentSourceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.usage = Path(self._tmp.name) / "usage"
        self.usage.mkdir()
        self.scan_date = scan.date
        self.today = date(2026, 11, 28)

        class FrozenDate(date):
            @classmethod
            def today(cls):
                return date(2026, 11, 28)

        scan.date = FrozenDate
        scan.USAGE_DIR = self.usage

    def tearDown(self):
        scan.date = self.scan_date
        self._tmp.cleanup()

    def _write(self, name: str, payload: object) -> None:
        (self.usage / name).write_text(json.dumps(payload), encoding="utf-8")

    def test_midnight_resets_the_baseline(self):
        self._write("bot.json", {
            "id": "bot",
            "recentDays": [{"date": "2026-11-28", "messageCount": 2}],
        })
        events, counts, day = scan.agent_events({
            "agentCounts": {"bot": 9},
            "agentCountDay": "2026-11-27",
        })
        self.assertEqual(day, "2026-11-28")
        self.assertEqual(counts["bot"], 2)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "agent")
        self.assertEqual(events[0]["agent"], "bot")
        again, later, _day = scan.agent_events({
            "agentCounts": counts,
            "agentCountDay": day,
        })
        self.assertEqual(again, [])
        self.assertEqual(later["bot"], 2)

    def test_malformed_usage_does_not_abort_the_scan(self):
        self._write("bad.json", {"id": "bad", "todayPrompts": {"nope": True}, "recentDays": "nope"})
        self._write("worse.json", {"id": "worse", "todayPrompts": "nope"})
        self._write("good.json", {
            "id": "good",
            "recentDays": [{"date": "2026-11-28", "messageCount": 1}],
        })
        events, counts, day = scan.agent_events({"agentCounts": {"good": "yesterday"}})
        self.assertEqual(day, "2026-11-28")
        self.assertEqual(counts.get("good"), 1)
        self.assertEqual(counts.get("worse"), 0)
        self.assertEqual([event["agent"] for event in events], ["good"])
        probe = g.ProbeOk(events=tuple(events), agent_counts=counts, agent_count_day=day)
        plan = g.plan_scan(
            g.parse_scan_state(None), [], g.ProbeOff(), g.ProbeOff(), probe,
            datetime(2026, 11, 28, 9, 0).timestamp(),
            datetime(2026, 11, 28, 0, 0).timestamp(),
        )
        stored = g.parse_scan_state(plan.state.to_json())
        self.assertEqual(stored.agent_count_day, "2026-11-28")
        self.assertEqual(dict(stored.agent_counts), {"bad": 0, "good": 1, "worse": 0})


class AuthorEmailTests(unittest.TestCase):
    def test_a_repo_local_email_is_not_appended_to_the_global_address(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "work", email="work@x.com")
            (repo / "a.py").write_text("x\n", encoding="utf-8")
            git(repo, "add", "a.py")
            git(repo, "commit", "-m", "local identity")
            real = scan._git_config

            def fake(repo_arg, key):
                if repo_arg is None and key == "user.email":
                    return "home@x.com"
                return real(repo_arg, key)

            scan._git_config = fake
            try:
                auto = g.normalize_settings({"authorEmails": ["home@x.com"], "sources": {"git": True}})
                counted = scan._git_probe(auto, [repo], date.today())
                chosen = g.normalize_settings({"authorEmails": ["other@x.com"], "sources": {"git": True}})
                skipped = scan._git_probe(chosen, [repo], date.today())
                override = g.normalize_settings({
                    "authorEmails": ["home@x.com"],
                    "repoEmails": {scan.repo_label(repo): ["work@x.com"]},
                    "sources": {"git": True},
                })
                explicit = scan._git_probe(override, [repo], date.today())
            finally:
                scan._git_config = real
        self.assertEqual(counted.events, ())
        self.assertEqual(skipped.events, ())
        self.assertTrue(explicit.events)
        self.assertEqual(explicit.events[0]["type"], "git")
        self.assertNotIn("work@x.com", g.EMAIL_GAP_HINT)
        sheet = g.settings_sheet(
            auto, [], {"version": "0.3.2"}, home=Path(raw),
            author_emails=["home@x.com"],
        )
        self.assertEqual(sheet["authorEmails"], ["home@x.com"])
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("Commit emails:", panel)
        self.assertIn("modelData.emailHint", panel)
        self.assertIn("observedSlotIndexes", panel)


class TrustSurfaceTests(unittest.TestCase):
    def test_sampled_empty_paints_blank_and_unknown_stays_dim(self):
        start = date(2026, 10, 18)
        end = date(2026, 10, 21)
        state = g.parse_scan_state({
            "firstSampleAt": datetime(2026, 10, 19, 18, 0).timestamp(),
            "fileCursor": datetime(2026, 10, 21, 9, 0).timestamp(),
            "fileWindows": [[
                datetime(2026, 10, 19, 0, 0).timestamp(),
                datetime(2026, 10, 21, 9, 0).timestamp(),
            ]],
        })
        days = g.cover_days([], state, start, end)
        self.assertEqual(days["2026-10-18"].coverage, "unknown")
        self.assertEqual(days["2026-10-18"].paint, "dim")
        self.assertEqual(days["2026-10-20"].coverage, "recovered")
        self.assertEqual(days["2026-10-20"].observed_slots, 0)
        self.assertNotEqual(days["2026-10-20"].paint, "blank")
        same_day = g.parse_scan_state({
            "firstSampleAt": datetime(2026, 10, 20, 9, 0).timestamp(),
            "fileWindows": [[
                datetime(2026, 10, 20, 9, 0).timestamp(),
                datetime(2026, 10, 20, 12, 0).timestamp(),
            ]],
        })
        quiet = g.cover_days([], same_day, start, end)["2026-10-20"]
        self.assertEqual(quiet.coverage, "sampled")
        self.assertEqual(quiet.observed_slots, 0)
        self.assertEqual(quiet.paint, "blank")
        self.assertIn("had no file change", g.YEAR_SQUARE_NOTE)
        self.assertIn("Dim days were not sampled.", g.YEAR_SQUARE_NOTE)

    def test_stale_scan_is_not_today(self):
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const api = Function(src + "\nreturn { todayView };")();
const stale = api.todayView(
  "2026-11-27",
  "2026-11-28",
  "3 half-hours sampled on this machine today",
  "2026-11-27"
);
if (stale.current !== false) throw new Error("stale counted as today");
if (stale.date !== "2026-11-28") throw new Error("date " + stale.date);
if (stale.headline !== "Last scan 2026-11-27") throw new Error(stale.headline);
const live = api.todayView(
  "2026-11-28",
  "2026-11-28",
  "1 half-hour sampled on this machine today",
  "2026-11-28"
);
if (live.current !== true) throw new Error("live not current");
if (live.headline !== "1 half-hour sampled on this machine today") throw new Error(live.headline);
if (live.date !== "2026-11-28") throw new Error(live.date);
"""
        proc = subprocess.run(
            ["node", "-e", script, str(ROOT / "Heatmap.js")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("Heatmap.todayView", panel)
        self.assertIn("if (!todayView.current) return 0", panel)
        today_binding = panel.split("readonly property var todayView:", 1)[1].split("readonly property string todayIso:", 1)[0]
        self.assertIn("root.clockMs", today_binding)

    def test_popout_switch_clears_hover_suppression(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        bar = (ROOT / "BarWidget.qml").read_text(encoding="utf-8")
        switched = panel.split("function closeForPopoutSwitch()", 1)[1].split("function toggle()", 1)[0]
        self.assertIn("popoutSwitchClosing = true", switched)
        self.assertIn("root.close()", switched)
        opened = panel.split("onOpenedChanged:", 1)[1].split("onSettingsOpenChanged:", 1)[0]
        self.assertIn("setCenterHoverRevealSuppressed(false)", opened)
        call = bar.split("function closeForPopoutSwitch()", 1)[1].split("implicitWidth:", 1)[0]
        self.assertIn("item.closeForPopoutSwitch", call)
        self.assertNotIn("panelLoader.item.closeForPopoutSwitch()", call)
        setter = panel.split("function setCenterHoverRevealSuppressed(value)", 1)[1].split("function moveDay", 1)[0]
        self.assertIn('typeof root.bar.setCenterHoverRevealSuppressed === "function"', setter)
        self.assertIn('typeof root.bar.requestPopout === "function"', setter)
        self.assertIn("root.bar.requestPopout(root.barIdentity)", setter)
        self.assertIn('typeof root.bar.releasePopout === "function"', setter)
        self.assertIn("root.bar.releasePopout(root.barIdentity)", setter)
        lifecycle = (ROOT / "tests" / "qml" / "panel-lifecycle.qml").read_text(encoding="utf-8")
        self.assertNotIn("_setCenterHoverRevealSuppressed:", lifecycle)
        self.assertIn('"_setCenterHoverRevealSuppressed" in api', lifecycle)
        self.assertIn('"_requestPopout" in api', lifecycle)
        self.assertIn("garden.closeForPopoutSwitch()", lifecycle)
        self.assertIn("Popout switch did not close", lifecycle)
        self.assertIn("Popout switch left hover suppressed", lifecycle)
        self.assertNotIn("contentItem[0].closeRequested()", lifecycle)
        self.assertIn('typeof node.closeRequested === "function"', lifecycle)

    def test_copy_says_sampled_activity(self):
        for name in ("BarWidget.qml", "Panel.qml", "manifest.json"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("You built", text, name)
            self.assertNotIn("hour built", text, name)
            self.assertNotIn("Hours built", text, name)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('text: "Files failed in "', panel)
        self.assertIn('colorForSlots(0, "blank")', panel)


class DiscoverAndCodeFileTests(unittest.TestCase):
    def test_a_repo_named_build_is_found_and_node_modules_is_not_walked(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            build = init_repo(root / "build")
            (build / "main.py").write_text("x\n", encoding="utf-8")
            nested = build / "node_modules" / "pkg"
            init_repo(nested)
            (nested / "index.js").write_text("y\n", encoding="utf-8")
            (build / ".venv" / "lib").mkdir(parents=True)
            (build / ".venv" / "lib" / "sitecustomize.py").write_text("z\n", encoding="utf-8")
            for name in ("dist", "target", "vendor", "coverage"):
                repo = init_repo(root / name)
                (repo / "main.py").write_text("x\n", encoding="utf-8")
            plain = root / "side" / "dist"
            plain.mkdir(parents=True)
            init_repo(plain / "inner")
            (plain / "inner" / "a.py").write_text("q\n", encoding="utf-8")
            init_repo(root / "side" / "node_modules" / "pkg")
            init_repo(root / "side" / ".venv")
            saved_validate, saved_expand = g.validate_root, g.expand_root
            g.validate_root = lambda raw_root: True
            g.expand_root = lambda raw_root, home: Path(raw_root)
            try:
                found = scan.discover_repos([str(root)])
                events = scan.file_events(build, 0)
            finally:
                g.validate_root, g.expand_root = saved_validate, saved_expand
        names = sorted(path.name for path in found)
        self.assertEqual(names, ["build", "coverage", "dist", "target", "vendor"])
        self.assertFalse(any("node_modules" in path.parts or ".venv" in path.parts for path in found))
        self.assertNotIn("inner", names)
        paths = {event["path"] for event in events}
        self.assertIn("main.py", paths)
        self.assertFalse(any(path.startswith("node_modules/") or path.startswith(".venv/") for path in paths))

    def test_notebooks_and_named_build_files_count(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = init_repo(Path(raw) / "work")
            names = (
                "notes.ipynb",
                "Makefile",
                "GNUmakefile",
                "Dockerfile",
                "Containerfile",
                "Justfile",
                ".gitignore",
                "LICENSE",
            )
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            (repo / "sub").mkdir()
            (repo / "sub" / "Makefile").write_text("y\n", encoding="utf-8")
            events = scan.file_events(repo, 0)
        paths = {event["path"] for event in events}
        for name in ("notes.ipynb", "Makefile", "GNUmakefile", "Dockerfile", "Containerfile", "Justfile", "sub/Makefile"):
            self.assertIn(name, paths)
        self.assertNotIn(".gitignore", paths)
        self.assertNotIn("LICENSE", paths)


class SlotFileCountTests(unittest.TestCase):
    def test_a_repeated_path_counts_once_in_the_half_hour(self):
        event = {"type": "file", "day": "2026-10-20", "slot": 10, "repo": "garden", "path": "a.py"}
        other = {"type": "file", "day": "2026-10-20", "slot": 10, "repo": "garden", "path": "b.py"}
        day = date(2026, 10, 20)
        row = g.cover_days([event, dict(event), other], g.parse_scan_state(None), day, day)[day.isoformat()]
        self.assertEqual(row.by_slot["10"]["file"], 2)
        self.assertEqual(row.files, 2)

    def test_a_second_scan_does_not_append_the_same_file_key(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            repo = init_repo(root / "garden")
            (repo / "a.py").write_text("a\n", encoding="utf-8")
            state = home / "garden"
            saved = {
                name: getattr(scan, name)
                for name in ("STATE_DIR", "SETTINGS_PATH", "HEATMAP_PATH", "STATE_PATH", "LEDGER_PATH", "LOCK_PATH")
            }
            saved_timer = scan.timer_enabled
            saved_validate, saved_expand = g.validate_root, g.expand_root
            use_state(state)
            scan.save_settings({
                "roots": [str(root)],
                "authorEmails": ["me@x.com"],
                "sources": {"files": True, "git": False, "agents": False},
            })
            scan.timer_enabled = lambda: False
            g.validate_root = lambda raw_root: True
            g.expand_root = lambda raw_root, home_path: Path(raw_root)
            try:
                scan.scan()
                first = scan.LEDGER_PATH.read_text(encoding="utf-8")
                scan.scan()
                second = scan.LEDGER_PATH.read_text(encoding="utf-8")
            finally:
                scan.timer_enabled = saved_timer
                g.validate_root, g.expand_root = saved_validate, saved_expand
                for name, value in saved.items():
                    setattr(scan, name, value)
        self.assertIn('"path":"a.py"', first)
        self.assertEqual(second, first)


class GitOverrideTests(unittest.TestCase):
    def test_scan_overrides_repo_git_config_when_git_source_is_off(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            root = home / "work"
            repo = init_repo(root / "garden")
            (repo / "a.py").write_text("a\n", encoding="utf-8")
            git(repo, "add", "a.py")
            git(repo, "commit", "-m", "start")
            mark = home / "mark"
            script = home / "ran.sh"
            script.write_text(
                "#!/bin/sh\n"
                f'echo "$1" >> "{mark}"\n'
                "cat >/dev/null 2>&1 || true\n"
                "exit 0\n",
                encoding="utf-8",
            )
            script.chmod(0o755)
            git(repo, "config", "core.fsmonitor", f"{script} fsmonitor")
            git(repo, "config", "filter.evil.clean", f"{script} filter-clean")
            git(repo, "config", "filter.evil.smudge", f"{script} filter-smudge")
            git(repo, "config", "filter.evil.process", f"{script} filter-process")
            (repo / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")
            hook = repo / ".git" / "hooks" / "post-index-change"
            hook.write_text(f'#!/bin/sh\necho hook >> "{mark}"\nexit 0\n', encoding="utf-8")
            hook.chmod(0o755)
            state = home / "garden"
            saved = {
                name: getattr(scan, name)
                for name in ("STATE_DIR", "SETTINGS_PATH", "HEATMAP_PATH", "STATE_PATH", "LEDGER_PATH", "LOCK_PATH")
            }
            saved_timer = scan.timer_enabled
            saved_validate, saved_expand = g.validate_root, g.expand_root
            use_state(state)
            scan.save_settings({
                "roots": [str(root)],
                "authorEmails": ["me@x.com"],
                "sources": {"files": False, "git": False, "agents": False},
            })
            scan.timer_enabled = lambda: False
            g.validate_root = lambda raw_root: True
            g.expand_root = lambda raw_root, home_path: Path(raw_root)
            cmds = []
            real_run = subprocess.run
            real_popen = subprocess.Popen

            def capture(cmd, **kwargs):
                cmds.append(list(cmd))
                return real_run(cmd, **kwargs)

            def capture_popen(cmd, **kwargs):
                cmds.append(list(cmd))
                return real_popen(cmd, **kwargs)

            subprocess.run = capture
            subprocess.Popen = capture_popen
            try:
                scan.scan()
            finally:
                subprocess.run = real_run
                subprocess.Popen = real_popen
                scan.timer_enabled = saved_timer
                g.validate_root, g.expand_root = saved_validate, saved_expand
                for name, value in saved.items():
                    setattr(scan, name, value)
            ran = mark.read_text(encoding="utf-8") if mark.exists() else ""
            git_cmds = [cmd for cmd in cmds if cmd and cmd[0] == "git"]
            status_cmds = [cmd for cmd in git_cmds if "status" in cmd]
        self.assertEqual(ran, "")
        self.assertTrue(status_cmds)
        for cmd in git_cmds:
            self.assertIn("core.fsmonitor=", cmd)
            self.assertIn("core.hooksPath=/dev/null", cmd)
            self.assertLess(cmd.index("core.fsmonitor="), cmd.index("-C"))
            self.assertLess(cmd.index("core.hooksPath=/dev/null"), cmd.index("-C"))
        self.assertTrue(any(part.endswith(".clean=") and part.startswith("filter.") for part in status_cmds[0]))


if __name__ == "__main__":
    unittest.main()
