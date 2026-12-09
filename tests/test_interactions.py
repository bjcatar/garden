"""Panel clicks, focus, and day hover match the layout."""
from __future__ import annotations

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import garden_lib as g  # noqa: E402

TODAY = date(2026, 10, 24)


def _slice(source: str, start: str, end: str) -> str:
    return source.split(start, 1)[1].split(end, 1)[0]


class InteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        cls.lifecycle = (ROOT / "tests" / "qml" / "panel-lifecycle.qml").read_text(encoding="utf-8")

    def test_sampled_blank_hover_differs_from_a_day_never_scanned(self):
        state = g.parse_scan_state({
            "firstSampleAt": datetime(2026, 10, 24, 0, 0).timestamp(),
            "fileWindows": [[
                datetime(2026, 10, 24, 0, 0).timestamp(),
                datetime(2026, 10, 24, 12, 0).timestamp(),
            ]],
        })
        blank = g.cover_days([], state, TODAY, TODAY)["2026-10-24"]
        self.assertEqual(blank.coverage, "sampled")
        self.assertEqual(blank.observed_slots, 0)
        unknown = g.cover_days([], g.parse_scan_state(None), TODAY, TODAY)["2026-10-24"]
        gap = g.cover_days(
            [],
            g.parse_scan_state({"firstSampleAt": datetime(2026, 10, 24, 9, 0).timestamp()}),
            TODAY,
            TODAY,
        )["2026-10-24"]
        self.assertEqual(g.day_hover(blank), "no file changes in the sampled window")
        self.assertEqual(g.day_hover(unknown), "not monitored yet")
        self.assertEqual(gap.coverage, "gap")
        self.assertEqual(g.day_hover(gap), "no successful scan")
        self.assertEqual(
            {g.day_hover(blank), g.day_hover(unknown), g.day_hover(gap)},
            {
                "no file changes in the sampled window",
                "not monitored yet",
                "no successful scan",
            },
        )

    def test_week_day_click_opens_year_on_that_day(self):
        week = _slice(self.panel, "model: root.shownWeek ? root.shownWeek.days : []", "text: modelData.weekday")
        self.assertIn("enabled: !modelData.future", week)
        self.assertIn("onClicked: root.selectYearDay(modelData.date)", week)
        select = _slice(self.panel, "function selectYearDay", "function releaseEditors")
        self.assertIn("root.keepYearSelection = true", select)
        self.assertIn('root.panelView = "year"', select)
        reveal = _slice(self.panel, "function revealYear", "function selectYearDay")
        self.assertIn("if (root.keepYearSelection)", reveal)
        self.assertLess(reveal.find("keepYearSelection"), reveal.find("root.selectedDate = root.todayIso"))
        self.assertIn('garden.selectYearDay("2026-06-15")', self.lifecycle)
        self.assertIn('garden.selectedDate === "2026-06-15"', self.lifecycle)

    def test_year_square_click_keeps_the_day_on_screen(self):
        square = _slice(self.panel, "hoverEnabled: true", "PanelToolTip")
        self.assertIn("enabled: modelData.inRange", self.panel)
        self.assertIn("onClicked: root.selectYearDay(modelData.date)", square)
        select = _slice(self.panel, "function selectYearDay", "function releaseEditors")
        year_branch = select.split('if (root.panelView === "year")', 1)[1]
        self.assertIn("yearFlick.holdToday = false", year_branch)
        self.assertIn("root.scrollYearTo(iso)", year_branch)

    def test_close_blurs_every_editor_before_hide(self):
        release = _slice(self.panel, "function releaseEditors", "function focusKeys")
        for field in ("rootField", "noteField", "dayNoteField", "emailRepoField", "emailField", "ignoreField"):
            self.assertIn(f"if ({field}) {field}.focus = false", release)
        close = _slice(self.panel, "function close()", "function closeForPopoutSwitch")
        self.assertLess(close.find("root.releaseEditors()"), close.find("root.controller.hide()"))
        self.assertLess(close.find("root.controller.hide()"), close.rfind("root.releaseEditors()"))
        self.assertLess(close.find("root.controller.hide()"), close.find("setCenterHoverRevealSuppressed(false)"))

    def test_view_switch_returns_key_focus(self):
        changed = _slice(self.panel, "onPanelViewChanged:", "function stepView")
        self.assertIn("root.focusKeys()", changed)
        focus = _slice(self.panel, "function focusKeys", "function localTodayIso")
        self.assertIn("root.releaseEditors()", focus)
        self.assertIn("keyCatcher.forceActiveFocus()", focus)

    def test_a_picked_day_is_not_replaced_on_rescan(self):
        select = _slice(self.panel, "function selectYearDay", "function releaseEditors")
        move = _slice(self.panel, "function moveDay", "function moveYear")
        self.assertIn("root.pinToday = false", select)
        self.assertIn("root.pinToday = false", move)
        apply = _slice(self.panel, "function applySnapshot", "function scanBin")
        self.assertIn("if (pinToday || !selectedDate)", apply)
        self.assertIn("garden.pinToday === false", self.lifecycle)
