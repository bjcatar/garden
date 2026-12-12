"""Year keys move the selected cell the way the grid is drawn."""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const api = Function(src + "\nreturn { keyStep, yearMoveDelta, yearStep, yearCell };")();
const first = "2026-01-01";
const last = "2026-12-31";
const start = "2026-10-21";
const origin = api.yearCell(start, first);

function expect(key, dColumn, dRow) {
  const step = api.keyStep(key);
  if (!step) throw new Error("no step for " + key);
  const next = api.yearStep(start, step.dx, step.dy, first, last);
  const cell = api.yearCell(next, first);
  if (cell.column !== origin.column + dColumn || cell.row !== origin.row + dRow) {
    throw new Error(key + " landed at column " + cell.column + " row " + cell.row
      + ", wanted column " + (origin.column + dColumn) + " row " + (origin.row + dRow));
  }
}

expect("Left", -1, 0);
expect("h", -1, 0);
expect("H", -1, 0);
expect("Right", 1, 0);
expect("l", 1, 0);
expect("L", 1, 0);
expect("Up", 0, -1);
expect("k", 0, -1);
expect("K", 0, -1);
expect("Down", 0, 1);
expect("j", 0, 1);
expect("J", 0, 1);

if (api.yearStep(last, 1, 0, first, last) !== last) throw new Error("right past today");
if (api.yearStep(last, 0, 1, first, last) !== last) throw new Error("down past today");
if (api.yearStep(first, -1, 0, first, last) !== first) throw new Error("left before the year");
if (api.yearStep(first, 0, -1, first, last) !== first) throw new Error("up before the year");
if (api.yearMoveDelta(1, 0) !== 7 || api.yearMoveDelta(0, 1) !== 1) throw new Error("delta");
"""


class YearKeyTests(unittest.TestCase):
    def test_arrows_and_letters_move_the_visible_cell(self):
        proc = subprocess.run(
            ["node", "-e", SCRIPT, str(ROOT / "Heatmap.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        handler = panel.split("onMoveRequested:", 1)[1].split("onTextKey:", 1)[0]
        self.assertIn("Heatmap.yearMoveDelta(dx, dy)", panel)
        self.assertIn("root.moveYear(dx, dy)", handler)
        self.assertNotIn("dy * 7", handler)
        self.assertNotIn("root.moveDay(dx)", handler)
        self.assertIn("root.moveProject(dy)", handler)
        self.assertIn("h/left and l/right change week", panel)
        self.assertIn("k/up and j/down change day", panel)
        self.assertIn("k/up and j/down change project", panel)
        keys = panel.split("onTextKey:", 1)[1].split("Flickable", 1)[0]
        self.assertIn('t === "1"', keys)
        self.assertIn('root.panelView = "year"', keys)
        self.assertIn('t === "2"', keys)
        self.assertIn('root.panelView = "week"', keys)
        self.assertIn('t === "3"', keys)
        self.assertIn('root.panelView = "projects"', keys)
        self.assertIn("1 year, 2 this week, 3 projects", panel)
