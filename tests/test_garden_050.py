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
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import garden_lib as g  # noqa: E402


def load_fixture():
    path = ROOT / "scripts" / "garden-fixture.py"
    loader = importlib.machinery.SourceFileLoader("garden_fixture_050", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


fixture = load_fixture()

TODAY = date(2026, 10, 24)
DESCRIPTION = (
    "A private year of coding on this Omarchy machine. "
    "A heatmap of sampled half-hours with a file change in folders you watch, "
    "plus your own local git commits."
)


def load_scan():
    path = BIN / "garden-scan"
    loader = importlib.machinery.SourceFileLoader("garden_scan_050", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


scan = load_scan()


def _state(at: datetime, files: str = "ok", git: str = "off", agents: str = "off", failures=()):
    raw = {
        "firstSampleAt": datetime(2026, 10, 24, 0, 0).timestamp(),
        "fileWindows": [[
            datetime(2026, 10, 24, 0, 0).timestamp(),
            datetime(2026, 10, 24, 12, 0).timestamp(),
        ]],
        "lastAttempt": {
            "at": at.timestamp(),
            "files": files,
            "git": git,
            "agents": agents,
        },
    }
    if failures:
        raw["fileFailures"] = list(failures)
    return g.parse_scan_state(raw)


class TrustHeaderTests(unittest.TestCase):
    def test_relative_age_uses_the_scan_clock_and_does_not_invent_one(self):
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const api = Function(src + "\nreturn { relativeAge, buildWeeks };")();
const now = Date.parse("2026-10-24T12:00:00Z");
if (api.relativeAge(now / 1000 - 180, now) !== "3m ago") throw new Error("3m");
if (api.relativeAge(now / 1000 - 59, now) !== "0m ago") throw new Error("0m");
if (api.relativeAge(now / 1000 - 3600, now) !== "1h ago") throw new Error("1h");
if (api.relativeAge(now / 1000 - 86400, now) !== "1d ago") throw new Error("1d");
if (api.relativeAge(now / 1000 + 30, now) !== "") throw new Error("future");
if (api.relativeAge(null, now) !== "") throw new Error("null");
const weeks = api.buildWeeks("2026-10-24", "2026-10-24", {});
const cell = weeks[0].filter(function(day) { return day.date === "2026-10-24"; })[0];
if (!cell || cell.hover !== "not monitored yet") throw new Error("missing hover " + JSON.stringify(cell));
"""
        proc = subprocess.run(
            ["node", "-e", script, str(ROOT / "Heatmap.js")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_header_warning_follows_the_timer_and_the_last_walk(self):
        at = datetime(2026, 10, 24, 11, 57)
        healthy = _state(at)
        self.assertEqual(g.scan_header_warning(healthy, True), "")
        self.assertEqual(g.scan_header_warning(healthy, False), "Timer off.")
        self.assertEqual(healthy.last_attempt_at, at.timestamp())
        failed = _state(at, files="failed", git="failed")
        self.assertEqual(g.scan_header_warning(failed, True), "Last scan failed.")
        partial = _state(at, files="failed", git="ok", failures=["notes"])
        warning = g.scan_header_warning(partial, True)
        self.assertIn("Last scan failed for files.", warning)
        self.assertIn("Files failed in notes.", warning)
        self.assertNotIn("Timer off.", warning)
        walked = _state(at, failures=["notes"])
        self.assertEqual(g.scan_header_warning(walked, True), "Files failed in notes.")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("function headerWarning()", panel)
        self.assertIn("function scanAgeText()", panel)
        self.assertIn("Heatmap.relativeAge", panel)
        self.assertIn("id: ageTimer", panel)
        self.assertIn("running: root.opened", panel)
        self.assertIn("text: root.headerWarning()", panel)
        self.assertIn("color: root.accent", panel)
        self.assertNotIn("lastScanAt", panel.split("function scanAgeText()", 1)[1].split("function headerWarning()", 1)[0])


class DayHoverTests(unittest.TestCase):
    def test_hover_names_half_hours_and_says_when_the_day_was_not_scanned(self):
        state = _state(datetime(2026, 10, 24, 11, 57))
        lit = g.cover_days(
            [
                {"type": "file", "day": "2026-10-24", "slot": 20, "repo": "garden", "path": "a.py"},
                {"type": "file", "day": "2026-10-24", "slot": 21, "repo": "notes", "path": "b.md"},
            ],
            state, TODAY, TODAY,
        )["2026-10-24"]
        hover = g.day_hover(lit)
        self.assertIn("2 half-hours sampled", hover)
        self.assertIn("10:00-10:30", hover)
        self.assertIn("10:30-11:00", hover)
        self.assertIn("garden", hover)
        self.assertIn("notes", hover)
        self.assertNotIn("agent", hover)
        blank = g.cover_days([], state, TODAY, TODAY)["2026-10-24"]
        self.assertEqual(blank.paint, "blank")
        self.assertEqual(g.day_hover(blank), "no file changes in the sampled window")
        unknown = g.cover_days([], g.parse_scan_state(None), TODAY, TODAY)["2026-10-24"]
        self.assertEqual(unknown.coverage, "unknown")
        self.assertEqual(g.day_hover(unknown), "not monitored yet")
        gap_state = g.parse_scan_state({
            "firstSampleAt": datetime(2026, 10, 24, 9, 0).timestamp(),
        })
        gap = g.cover_days([], gap_state, TODAY, TODAY)["2026-10-24"]
        self.assertEqual(gap.coverage, "gap")
        self.assertEqual(g.day_hover(gap), "no successful scan")
        self.assertNotEqual(g.day_hover(blank), g.day_hover(unknown))
        self.assertNotEqual(g.day_hover(blank), g.day_hover(gap))
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        tip = panel.split("PanelToolTip {", 1)[1].split("}", 1)[0]
        self.assertIn('modelData.hover || "not monitored yet"', tip)
        self.assertNotIn("repos", tip)
        self.assertIn("function keyHintLine()", panel)
        self.assertIn("Esc close", panel)
        self.assertIn("c copy week", panel)
        self.assertNotIn("agent edit", panel)


class AgentLensTests(unittest.TestCase):
    def test_agent_counter_does_not_light_a_square_until_the_lens_is_on(self):
        self.assertIs(g.DEFAULT_SETTINGS["agentCounterLens"], False)
        stored = g.normalize_settings({"agentCounterLens": True, "sources": {"agents": True}})
        self.assertIs(stored["agentCounterLens"], True)
        self.assertIs(g.normalize_settings({})["agentCounterLens"], False)
        self.assertIs(g.normalize_settings({"agentCounterLens": "on"})["agentCounterLens"], False)
        state = _state(datetime(2026, 10, 24, 11, 57), agents="ok")
        events = [
            {"type": "file", "day": "2026-10-24", "slot": 20, "repo": "garden", "path": "a.py"},
            {"type": "agent", "day": "2026-10-24", "slot": 22, "agent": "bot"},
        ]
        day = g.cover_days(events, state, TODAY, TODAY)["2026-10-24"]
        self.assertEqual(day.observed_slot_indexes, (20,))
        self.assertEqual(day.paint, "lit")
        self.assertEqual(day.agent_slots, (22,))
        off = day.as_heatmap_day(agent_lens=False)
        on = day.as_heatmap_day(agent_lens=True)
        self.assertNotIn("agentSlots", off)
        self.assertNotIn("agent counter moved", off["hover"])
        self.assertEqual(off["paint"], on["paint"])
        self.assertEqual(off["observedSlots"], on["observedSlots"])
        self.assertEqual(off["slotIndexes"], [20])
        self.assertEqual(on["agentSlots"], [22])
        self.assertIn("agent counter moved", on["hover"])
        self.assertNotIn("agent edit", on["hover"])
        alone = g.cover_days(
            [{"type": "agent", "day": "2026-10-24", "slot": 22, "agent": "bot"}],
            g.parse_scan_state(None), TODAY, TODAY,
        )["2026-10-24"]
        self.assertEqual(alone.observed_slots, 0)
        self.assertNotEqual(alone.paint, "lit")
        self.assertEqual(g.day_hover(alone, agent_lens=False), "not monitored yet")
        self.assertIn("agent counter moved", g.day_hover(alone, agent_lens=True))
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("root.snapshot.agentCounterLens === true", panel)
        self.assertIn('"agent counter moved"', panel)
        self.assertNotIn("agent edit", panel)
        marked = panel.split("function agentSlotMarked", 1)[1].split("function ", 1)[0]
        self.assertIn("agentCounterLens !== true", marked)
        at = datetime.combine(date.today(), datetime.min.time()).replace(hour=11, minute=57)
        iso = at.date().isoformat()
        snap = scan.build_heatmap(
            {
                "roots": [],
                "excludeRepos": [],
                "sources": {"agents": True},
                "agentCounterLens": False,
                "slotMinutes": 30,
            },
            _state(at, agents="ok"),
            [],
            [
                {"type": "file", "day": iso, "slot": 20, "repo": "garden", "path": "a.py"},
                {"type": "agent", "day": iso, "slot": 22, "agent": "bot"},
            ],
        )
        row = snap["days"][iso]
        self.assertEqual(snap["lastAttemptAt"], at.timestamp())
        self.assertIs(snap["agentCounterLens"], False)
        self.assertNotIn("agentSlots", row)
        self.assertEqual(row["observedSlotIndexes"], [20])
        self.assertEqual(row["paint"], "lit")
        self.assertNotIn("agent counter moved", row["hover"])

    def test_cli_lens_stays_off_until_it_is_set(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            env = os.environ.copy()
            env["HOME"] = str(home)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(BIN / "garden-scan"), *args],
                    capture_output=True, text=True, env=env, check=False,
                )

            sheet = run("--settings-sheet")
            self.assertEqual(sheet.returncode, 0, sheet.stderr)
            self.assertIs(json.loads(sheet.stdout)["agentCounterLens"], False)
            enabled = run("--set-agent-counter-lens", "on")
            self.assertEqual(enabled.returncode, 0, enabled.stderr)
            self.assertIs(json.loads(enabled.stdout)["agentCounterLens"], True)
            stored = home / ".local" / "state" / "omarchy" / "garden" / "settings.json"
            self.assertIs(json.loads(stored.read_text(encoding="utf-8"))["agentCounterLens"], True)
            self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)
            rejected = run("--set-agent-counter-lens", "maybe")
            self.assertEqual(rejected.returncode, 2)
            self.assertIs(json.loads(stored.read_text(encoding="utf-8"))["agentCounterLens"], True)
            disabled = run("--set-agent-counter-lens", "off")
            self.assertEqual(disabled.returncode, 0, disabled.stderr)
            self.assertIs(json.loads(stored.read_text(encoding="utf-8"))["agentCounterLens"], False)


class FixtureTests(unittest.TestCase):
    def test_fixture_writes_a_private_year_with_generic_projects(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "garden"
            now = datetime(2026, 10, 24, 12, 0).timestamp()
            fixture.write_fixture(dest, TODAY, now)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
            for name in ("heatmap.json", "state.json", "settings.json"):
                path = dest / name
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, name)
            text = (dest / "heatmap.json").read_text(encoding="utf-8")
            home = str(Path.home())
            self.assertNotIn(home, text)
            self.assertNotIn("/home/", text)
            self.assertNotIn("/Users/", text)
            snap = json.loads(text)
            settings = json.loads((dest / "settings.json").read_text(encoding="utf-8"))
        self.assertIs(snap["agentCounterLens"], False)
        self.assertEqual(snap["scanWarning"], "")
        self.assertEqual(snap["lastAttemptAt"], now - 180)
        self.assertEqual(snap["timerEnabled"], True)
        names = {row["name"] for row in snap["repos"]}
        self.assertEqual(names, {"garden", "dotfiles", "notes"})
        hovers = [row["hover"] for row in snap["days"].values()]
        self.assertTrue(any(item == "no file changes in the sampled window" for item in hovers))
        self.assertFalse(any(item == "no data/unknown" for item in hovers))
        lit = [item for item in hovers if "half-hour" in item]
        self.assertTrue(lit)
        self.assertTrue(any("garden" in item or "dotfiles" in item or "notes" in item for item in lit))
        blob = json.dumps(snap)
        self.assertNotIn("agentSlots", blob)
        self.assertNotIn("agent counter moved", blob)
        self.assertNotIn("agent edit", blob)
        self.assertIs(settings["agentCounterLens"], False)

    def test_fixture_fills_every_week_of_the_visible_year(self):
        now = datetime(2026, 10, 24, 12, 0).timestamp()
        first = fixture.fixture_events(TODAY)
        self.assertEqual(first, fixture.fixture_events(TODAY))
        snap = fixture.fixture_snapshot(TODAY, now)
        start = date.fromisoformat(snap["range"]["start"])
        end = date.fromisoformat(snap["range"]["end"])
        self.assertEqual(start, TODAY - timedelta(days=364))
        self.assertEqual(end, TODAY)
        days = snap["days"]
        self.assertEqual(days[TODAY.isoformat()]["observedSlots"], 4)
        months: dict[str, int] = {}
        weekday_active = weekday_total = weekend_active = weekend_total = 0
        busiest = 0
        week = start - timedelta(days=(start.weekday() + 1) % 7)
        while week <= end:
            visible = []
            for offset in range(7):
                day = week + timedelta(days=offset)
                if day < start or day > end:
                    continue
                row = days[day.isoformat()]
                self.assertNotIn(row["coverage"], ("unknown", "gap"), day.isoformat())
                visible.append(row)
                observed = int(row["observedSlots"])
                busiest = max(busiest, observed)
                month = day.isoformat()[:7]
                months[month] = months.get(month, 0) + observed
                if day.weekday() >= 5:
                    weekend_total += 1
                    weekend_active += observed > 0
                else:
                    weekday_total += 1
                    weekday_active += observed > 0
                for name in row["repos"]:
                    self.assertIn(name, {"garden", "dotfiles", "notes"})
            self.assertTrue(visible)
            self.assertTrue(any(int(row["observedSlots"]) > 0 for row in visible), week.isoformat())
            week += timedelta(days=7)
        self.assertGreaterEqual(busiest, 4)
        self.assertTrue(months)
        self.assertTrue(all(count > 0 for count in months.values()), months)
        self.assertGreater(weekday_active / weekday_total, weekend_active / weekend_total)
        text = json.dumps(snap)
        self.assertNotIn(str(Path.home()), text)
        self.assertNotIn("/home/", text)
        self.assertNotIn("/Users/", text)


class YearScrollTests(unittest.TestCase):
    def test_year_scroll_retries_until_the_grid_has_a_width(self):
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        body = panel.split("function scrollToToday()", 1)[1].split("onContentWidthChanged", 1)[0]
        self.assertIn("width < 1", body)
        self.assertNotIn("pendingToday", panel)
        self.assertNotIn("yearPlaced", panel)
        self.assertIn("onWidthChanged: Qt.callLater(scrollToToday)", panel)
        self.assertIn("onContentWidthChanged: Qt.callLater(scrollToToday)", panel)
        self.assertIn("if (moving) holdToday = false", panel)
        opened = panel.split("onOpenedChanged:", 1)[1].split("onViewedWeekChanged:", 1)[0]
        self.assertIn("root.revealYear()", opened)
        switched = panel.split("onPanelViewChanged:", 1)[1].split("readonly property var activityReport", 1)[0]
        self.assertIn("root.revealYear()", switched)
        self.assertIn("root.selectedDate = root.todayIso", panel.split("function revealYear()", 1)[1].split("function localTodayIso", 1)[0])


class ListingTests(unittest.TestCase):
    def test_manifest_description_matches_the_readme(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.5.4")
        self.assertEqual(manifest["description"], DESCRIPTION)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(DESCRIPTION, readme)
        for banned in ("not token usage", "token usage", "token meter", "token totals"):
            self.assertNotIn(banned, manifest["description"].lower())
            self.assertNotIn(banned, readme.lower())
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        refresh = panel.split("function refresh()", 1)[1].split("function scanIfStale()", 1)[0]
        self.assertIn("if (root.previewMode) return", refresh)
