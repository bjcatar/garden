"""Behavior for the 0.5.3 review findings."""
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
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402


def load_scan(name: str):
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


scan = load_scan("garden_scan_053")


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "me@x.com")
    git(path, "config", "user.name", "Test")
    return path


class NonUtf8ListingTests(unittest.TestCase):
    def test_a_latin1_filename_fails_that_repo_only(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bad = init_repo(root / "bad")
            good = init_repo(root / "good")
            fd = os.open(bad / os.fsdecode(b"caf\xe9.py"), os.O_CREAT | os.O_WRONLY, 0o644)
            os.close(fd)
            (good / "ok.py").write_text("x\n", encoding="utf-8")
            settings = {
                "sources": {"files": True, "git": False, "agents": False},
                "excludeRepos": [],
                "roots": [],
            }
            probe = scan._file_probe(settings, [bad, good], g.parse_scan_state(None), 0)
            self.assertIn(scan.repo_label(bad), probe.paths)
            self.assertNotIn(scan.repo_label(good), probe.paths)
            self.assertTrue(any(event.get("path") == "ok.py" for event in probe.events))
            self.assertFalse(any(event.get("repo") == scan.repo_label(bad) for event in probe.events))


class AgentCollectionTests(unittest.TestCase):
    def test_the_lens_says_collection_is_off_until_the_source_is_on(self):
        off = g.settings_sheet(g.DEFAULT_SETTINGS, [], None, home=Path("/tmp"))
        self.assertIs(off["agentsCollecting"], False)
        on = g.settings_sheet({"sources": {"agents": True}}, [], None, home=Path("/tmp"))
        self.assertIs(on["agentsCollecting"], True)
        self.assertIs(on["agentCounterLens"], False)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("Agent collection is off, so this stays empty.", panel)
        self.assertIn("Set sources.agents to true in settings.json to record counters.", panel)


class RecomputeLockTests(unittest.TestCase):
    def test_recompute_reads_the_ledger_under_the_lock(self):
        inside = {"lock": False, "ledger": False}
        originals = (scan.with_lock, scan.load_ledger, scan.load_settings, scan.load_notes)

        def locked(fn):
            inside["lock"] = True
            try:
                return fn()
            finally:
                inside["lock"] = False

        def ledger():
            inside["ledger"] = inside["lock"]
            return [{"type": "file", "day": "2026-10-20", "slot": 4, "repo": "garden", "path": "a.py"}]

        scan.with_lock = locked
        scan.load_ledger = ledger
        scan.load_settings = lambda: {"excludeRepos": []}
        scan.load_notes = lambda: {"weeks": {}, "days": {}}
        try:
            week = scan._recompute_week(
                {"range": {"start": "2026-10-01", "end": "2026-10-24"}, "days": {}, "repos": []},
                date(2026, 10, 20),
            )
        finally:
            scan.with_lock, scan.load_ledger, scan.load_settings, scan.load_notes = originals
        self.assertTrue(inside["ledger"])
        self.assertIn("a.py", week["markdown"])


class CheckoutChoiceTests(unittest.TestCase):
    def test_branch_and_dirty_follow_the_most_recent_checkout(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            main = root / "main"
            linked = root / "linked"
            main.mkdir()
            linked.mkdir()
            originals = (scan.repo_label, scan._worktree_status, scan._checkout_activity)
            scan.repo_label = lambda path: "demo"
            scan._worktree_status = lambda path: ("main", 0) if path == main else ("feature", 3)
            scan._checkout_activity = lambda path: 5.0
            try:
                self.assertEqual(scan._project_checkouts([main, linked]), [main])
                self.assertEqual(scan._worktrees([main, linked], []), {"demo": ("main", 0)})
                scan._checkout_activity = lambda path: 10.0 if path == linked else 1.0
                self.assertEqual(scan._project_checkouts([main, linked]), [linked])
                self.assertEqual(scan._worktrees([main, linked], []), {"demo": ("feature", 3)})
            finally:
                scan.repo_label, scan._worktree_status, scan._checkout_activity = originals


class MtimeTieTests(unittest.TestCase):
    def test_the_later_mtime_names_the_project_when_the_slot_matches(self):
        events = [
            {"type": "file", "day": "2026-10-24", "slot": 28, "repo": "garden", "path": "src/early.py", "mtime": 200.0},
            {"type": "file", "day": "2026-10-24", "slot": 28, "repo": "garden", "path": "src/late.py", "mtime": 100.0},
        ]
        touched = g.summarize_activity(events, date(2026, 10, 24))["projects"][0]["lastTouched"]
        self.assertEqual(touched["path"], "src/early.py")
        listed = [
            {"type": "file", "day": "2026-10-24", "slot": 28, "repo": "garden", "path": "src/old.py"},
            {"type": "file", "day": "2026-10-24", "slot": 28, "repo": "garden", "path": "src/new.py"},
        ]
        plain = g.summarize_activity(listed, date(2026, 10, 24))["projects"][0]["lastTouched"]
        self.assertEqual(plain["path"], "src/new.py")

    def test_a_file_event_keeps_its_mtime(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            path = root / "now.py"
            path.write_text("x\n", encoding="utf-8")
            stamped = path.stat().st_mtime
            events = scan.file_events_dir(root, 0)
            self.assertEqual(events[0]["path"], "now.py")
            self.assertEqual(events[0]["mtime"], stamped)


class LedgerCompactTests(unittest.TestCase):
    def test_compaction_drops_events_older_than_365_days_and_stays_put(self):
        today = date(2026, 10, 24)
        start = g.ledger_keep_start(today)
        self.assertEqual((today - start).days, 364)
        old = {"type": "file", "day": (start - timedelta(days=1)).isoformat(), "slot": 1, "repo": "garden", "path": "a.py"}
        edge = {"type": "file", "day": start.isoformat(), "slot": 2, "repo": "garden", "path": "b.py"}
        text = json.dumps(old) + "\n{nope\n" + json.dumps(edge) + "\n"
        body = g.compact_ledger_text(text, start)
        self.assertNotIn(old["day"], body)
        self.assertIn(edge["day"], body)
        self.assertIn("{nope", body)
        self.assertEqual(g.compact_ledger_text(body, start), body)
        source = (ROOT / "bin" / "garden-scan").read_text(encoding="utf-8")
        scan_body = source.split("def scan()", 1)[1].split("def with_lock", 1)[0]
        self.assertLess(scan_body.find("_compact_ledger(today)"), scan_body.find("load_ledger()"))
        self.assertIn("keeps 365 days", (ROOT / "README.md").read_text(encoding="utf-8"))


class EarlierWeekTests(unittest.TestCase):
    def test_earlier_weeks_parse_each_event_once(self):
        events = [
            {"type": "file", "day": "2026-06-02", "slot": 10, "repo": "garden", "path": "a.py"},
            {"type": "file", "day": "2026-10-24", "slot": 12, "repo": "garden", "path": "b.py"},
        ]
        calls = {"n": 0}
        original = g._parse_event

        def counted(raw):
            calls["n"] += 1
            return original(raw)

        g._parse_event = counted
        try:
            found = g.earlier_weeks(events, date(2026, 10, 24))
        finally:
            g._parse_event = original
        self.assertEqual(calls["n"], len(events))
        direct = g.summarize_activity(events, date(2026, 10, 24), week_of=date(2026, 6, 2))["week"]
        self.assertEqual(found["2026-06-01"]["markdown"], direct["markdown"])


class WeekCoverageTests(unittest.TestCase):
    def test_the_summary_and_markdown_count_coverage(self):
        events = [{"type": "file", "day": "2026-10-24", "slot": 10, "repo": "garden", "path": "a.py"}]
        coverage = {"2026-10-24": "sampled", "2026-10-23": "gap"}
        week = g.summarize_activity(events, date(2026, 10, 24), coverage)["week"]
        self.assertEqual(g.week_summary(week)["coverage"], {"gap": 1, "sampled": 1})
        self.assertIn("Coverage: 1 gap, 1 sampled", week["markdown"])
        quiet = g.summarize_activity([], date(2026, 10, 24))["week"]
        self.assertNotIn("coverage", g.week_summary(quiet))
        self.assertNotIn("Coverage:", quiet["markdown"])


class IgnoreSubjectReadTests(unittest.TestCase):
    def test_a_stored_commit_is_filtered_when_it_is_read(self):
        events = [
            {"type": "git", "day": "2026-10-24", "slot": 10, "hash": "abc", "subject": "vault backup: noon", "repo": "garden"},
            {"type": "git", "day": "2026-10-24", "slot": 11, "hash": "def", "subject": "fix hover", "repo": "garden"},
        ]
        kept = scan._visible_events(events, [], [], date(2026, 10, 1))
        self.assertEqual([event["subject"] for event in kept], ["fix hover"])
        custom = scan._visible_events(events, [], [], date(2026, 10, 1), r"^fix")
        self.assertEqual([event["subject"] for event in custom], ["vault backup: noon"])


class DocTests(unittest.TestCase):
    def test_the_readme_says_a_saved_week_note_is_exported(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Copy and the week export include that saved note.", readme)
        self.assertNotIn("blank Note section to fill in after you paste", readme)

    def test_the_readme_says_the_repeated_dst_hour_shares_a_slot(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("When daylight saving time repeats an hour, both occurrences share that slot", readme)

    def test_the_preview_source_is_the_fixture_launch(self):
        page = (ROOT / "docs" / "PUBLISH.md").read_text(encoding="utf-8")
        self.assertIn("python3 scripts/garden-fixture.py --launch", page)
        self.assertIn("panel region only", page)
        self.assertIn("scrolled to today", page)
        self.assertNotIn("grim", page)
        self.assertNotIn("spectacle", page)


class ClipboardTests(unittest.TestCase):
    def test_copy_waits_for_the_clipboard_exit_code(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        paste = panel.split("function pasteToClipboard", 1)[1].split("function copyWeek", 1)[0]
        self.assertNotIn("gardenNotify", paste)
        self.assertNotIn("execDetached", paste)
        self.assertIn("copyProc.running = true", paste)
        exited = panel.split("id: copyProc", 1)[1].split("id: noteProc", 1)[0]
        copied = exited.find("Week note copied")
        self.assertGreater(copied, exited.find("code === 0"))
        self.assertGreater(exited.find("Resume copied"), copied)
        self.assertIn("Could not copy the week note.", exited)


class NoteTargetTests(unittest.TestCase):
    def test_a_focused_note_keeps_the_date_it_was_loaded_for(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        day = panel.split("function syncDayNote()", 1)[1].split("function saveWeekNote()", 1)[0]
        self.assertLess(day.find("activeFocus) return"), day.find("root.dayNoteDate = root.selectedDate"))
        save_day = panel.split("function saveDayNote()", 1)[1].split("function saveRepoEmails()", 1)[0]
        self.assertIn('"--set-day-note", root.dayNoteDate', save_day)
        self.assertNotIn("root.selectedDate", save_day)
        week = panel.split("function syncNoteField()", 1)[1].split("function syncDayNote()", 1)[0]
        self.assertLess(week.find("activeFocus) return"), week.find("root.weekNoteKey"))
        save_week = panel.split("function saveWeekNote()", 1)[1].split("function saveDayNote()", 1)[0]
        self.assertIn('"--set-week-note", root.weekNoteKey', save_week)
        self.assertNotIn("week.start", save_week)


class FutureMtimeTests(unittest.TestCase):
    def test_a_future_mtime_does_not_land_on_tomorrow(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            now = time.time()
            (root / "now.py").write_text("x\n", encoding="utf-8")
            later = root / "later.py"
            later.write_text("y\n", encoding="utf-8")
            os.utime(later, (now + 86400, now + 86400))
            walked = scan.file_events_dir(root, 0, now=now)
            listed = scan._parse_file_listing("now.py\0later.py\0", root, 0, now)
            tomorrow = (datetime.fromtimestamp(now) + timedelta(days=1)).date().isoformat()
            for events in (walked, listed):
                self.assertEqual(sorted(event["path"] for event in events), ["now.py"])
                self.assertNotIn(tomorrow, {event["day"] for event in events})


class ShortWriteTests(unittest.TestCase):
    def test_a_short_os_write_is_finished(self):
        real = scan.os.write

        def short(fd, data):
            return real(fd, bytes(data[:1]))

        scan.os.write = short
        try:
            with tempfile.TemporaryDirectory() as raw:
                path = Path(raw) / "out"
                fd = os.open(str(path), os.O_CREAT | os.O_WRONLY, 0o600)
                try:
                    scan._write_all(fd, b"abcdef")
                finally:
                    os.close(fd)
                self.assertEqual(path.read_bytes(), b"abcdef")
        finally:
            scan.os.write = real


class StoredWindowTests(unittest.TestCase):
    def test_a_wide_window_does_not_call_the_unscanned_gap_sampled(self):
        start = datetime(2026, 10, 24, 16, 30)
        end = datetime(2026, 12, 12, 11, 16)
        last_before = datetime(2026, 12, 10, 7, 49)
        resume = datetime(2026, 12, 12, 11, 11)
        runs = []
        stamp = start
        while stamp <= last_before:
            runs.append(stamp.timestamp())
            stamp += timedelta(minutes=15)
        runs.append(resume.timestamp())
        raw = {
            "firstSampleAt": start.timestamp(),
            "fileCursor": end.timestamp(),
            "fileWindows": [[start.timestamp(), end.timestamp()]],
            "scanRuns": runs,
        }
        state = g.parse_scan_state(raw)
        again = g.parse_scan_state(state.to_json())
        self.assertEqual(again.file_windows, state.file_windows)
        days = g.cover_days([], state, date(2026, 10, 24), date(2026, 12, 12))
        for iso in ("2026-12-10", "2026-12-11"):
            day = days[iso]
            self.assertNotEqual(day.coverage, "sampled", day.label)
            self.assertNotEqual(day.paint, "blank", day.label)
        self.assertEqual(days["2026-12-09"].coverage, "sampled")
        self.assertEqual(days["2026-12-09"].paint, "blank")
        capped = g.parse_scan_state({
            "firstSampleAt": start.timestamp(),
            "fileCursor": end.timestamp(),
            "fileWindows": [[start.timestamp(), end.timestamp()]],
        })
        quiet = g.cover_days([], capped, date(2026, 12, 9), date(2026, 12, 12))
        self.assertNotEqual(quiet["2026-12-10"].coverage, "sampled")
        self.assertNotEqual(quiet["2026-12-11"].coverage, "sampled")
        self.assertNotEqual(quiet["2026-12-10"].paint, "blank")
        self.assertNotEqual(quiet["2026-12-11"].paint, "blank")
        self.assertEqual(g.parse_scan_state(capped.to_json()).file_windows, capped.file_windows)

    def test_a_finished_journal_line_is_a_scan_run(self):
        finished = int(datetime(2026, 12, 10, 7, 49).timestamp() * 1_000_000)
        missed = int(datetime(2026, 12, 11, 1, 0).timestamp() * 1_000_000)
        text = "\n".join((
            json.dumps({
                "__REALTIME_TIMESTAMP": str(finished),
                "MESSAGE": "Finished Garden activity scan (local coding heatmap).",
            }),
            json.dumps({
                "__REALTIME_TIMESTAMP": str(missed),
                "MESSAGE": "Failed to start Garden activity scan (local coding heatmap).",
            }),
            "not json",
        ))
        self.assertEqual(
            g.parse_journal_runs(text),
            (datetime(2026, 12, 10, 7, 49).timestamp(),),
        )
        short = f"{int(datetime(2026, 12, 12, 11, 11).timestamp())} host systemd[1]: Finished Garden activity scan (local coding heatmap)."
        self.assertEqual(
            g.parse_journal_runs(short),
            (float(int(datetime(2026, 12, 12, 11, 11).timestamp())),),
        )
