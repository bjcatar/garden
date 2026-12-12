#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import garden_lib as g  # noqa: E402

PROJECTS = ("garden", "dotfiles", "notes")
FIXTURE_SEED = 501
YEAR_DAYS = 364
SHELL_QML = """import QtQuick
import Quickshell
import qs.Ui
import "./garden" as Garden
ShellRoot {
  PluginBarApi {
    id: api
    pluginId: "bjcatar.garden"
    moduleName: "bjcatar.garden"
    foreground: "#e7e7e7"
    fontFamily: "monospace"
  }
  Garden.Panel {
    id: garden
    bar: api
    firstScanDone: true
    Component.onCompleted: garden.open()
  }
}
"""


def _chmod_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _write_private(path: Path, text: str) -> None:
    _chmod_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


def _sunday(day: date) -> date:
    return day - timedelta(days=(day.weekday() + 1) % 7)


def _file_event(day: date, slot: int, index: int) -> dict:
    return {
        "type": "file",
        "day": day.isoformat(),
        "slot": slot,
        "repo": PROJECTS[(day.toordinal() + index) % len(PROJECTS)],
        "path": "src.py" if index % 2 == 0 else "notes.md",
    }


def _day_roll(day: date) -> random.Random:
    return random.Random((FIXTURE_SEED << 16) ^ day.toordinal())


def _slots_for(day: date, today: date) -> list[int]:
    """Half-hours for one day. Today is a short afternoon run. Other days follow a weekday rhythm."""
    if day == today:
        return [28, 29, 30, 32]
    if (day.toordinal() // 28) % 9 == 0 and day.weekday() < 2 and (day.toordinal() % 28) < 2:
        return []
    rng = _day_roll(day)
    if day.weekday() >= 5:
        if rng.random() > 0.22:
            return []
        return [20 + rng.randrange(4)]
    roll = rng.random()
    if roll < 0.08:
        return []
    if roll < 0.20:
        start = 16 + rng.randrange(6)
        count = 4 + rng.randrange(3)
        return [slot for slot in range(start, start + count) if slot < 42]
    count = 1 if roll < 0.62 else 2
    start = 15 + rng.randrange(12)
    return [start + offset for offset in range(count)]


def fixture_events(today: date) -> list[dict]:
    """Seeded file samples for the trailing year, plus one local commit."""
    start = today - timedelta(days=YEAR_DAYS)
    events: list[dict] = []
    covered: set[date] = set()
    day = start
    while day <= today:
        slots = _slots_for(day, today)
        for index, slot in enumerate(slots):
            events.append(_file_event(day, slot, index))
        if slots:
            covered.add(day)
        day += timedelta(days=1)
    week = _sunday(start)
    while week <= today:
        days = [week + timedelta(days=offset) for offset in range(7)]
        visible = [item for item in days if start <= item <= today]
        if visible and not any(item in covered for item in visible):
            pick = next((item for item in visible if item.weekday() < 5 and item != today), visible[0])
            events.append(_file_event(pick, 18, 0))
            covered.add(pick)
        week += timedelta(days=7)
    git_day = today
    while git_day.weekday() != 5:
        git_day -= timedelta(days=1)
    if git_day >= start and git_day not in covered:
        events.append({
            "type": "git",
            "day": git_day.isoformat(),
            "slot": 20,
            "repo": "garden",
            "hash": "fixturegit01",
            "subject": "sync notes",
        })
    return events


def fixture_snapshot(today: date | None = None, now: float | None = None) -> dict:
    today = today or date.today()
    now = time_now() if now is None else now
    start = today - timedelta(days=YEAR_DAYS)
    window_start = datetime.combine(start, datetime.min.time()).timestamp()
    scanned_at = now - 180
    runs = []
    step = 15 * 60
    stamp = window_start + step
    while stamp < now:
        runs.append(stamp)
        stamp += step
    runs.append(now)
    state = g.parse_scan_state({
        "firstSampleAt": window_start,
        "fileCursor": now,
        "fileWindows": [[window_start, now]],
        "scanRuns": runs,
        "okAt": {"files": scanned_at, "git": scanned_at, "agents": None},
        "lastAttempt": {
            "at": scanned_at,
            "files": "ok",
            "git": "ok",
            "agents": "off",
        },
    })
    events = fixture_events(today)
    covered = g.cover_days(events, state, start, today)
    days = {iso: day.as_heatmap_day(agent_lens=False) for iso, day in covered.items()}
    coverage = {iso: row["coverage"] for iso, row in days.items()}
    activity = g.summarize_activity(events, today, coverage)
    today_iso = today.isoformat()
    today_row = days.get(today_iso) or {}
    return {
        "generatedAt": datetime.fromtimestamp(now).replace(microsecond=0).isoformat(timespec="seconds"),
        "range": {"start": start.isoformat(), "end": today_iso},
        "today": {"date": today_iso, **today_row},
        "days": days,
        "totalSlots": sum(int(row.get("observedSlots") or 0) for row in days.values()),
        "activeDays": sum(1 for row in days.values() if int(row.get("observedSlots") or 0) > 0),
        "roots": ["~/Projects"],
        "repos": [
            {"path": name, "name": name, "label": name, "muted": False}
            for name in PROJECTS
        ],
        "sources": {"files": True, "git": True, "agents": False},
        "agentCounterLens": False,
        "slotMinutes": 30,
        "yearNote": g.year_square_note(days),
        "activity": activity,
        "scanStatus": g.scan_status_text(state, True),
        "scanWarning": g.scan_header_warning(state, True),
        "lastAttemptAt": state.last_attempt_at,
        "fileFailures": [],
        "timerEnabled": True,
        "dayNotes": {},
    }


def time_now() -> float:
    return time.time()


def write_fixture(dest: Path, today: date | None = None, now: float | None = None) -> None:
    dest = Path(dest)
    _chmod_dir(dest)
    snap = fixture_snapshot(today, now)
    _write_private(dest / "heatmap.json", json.dumps(snap) + "\n")
    _write_private(dest / "state.json", json.dumps({
        "fileCursor": 0,
        "fileWindows": [],
        "agentCounts": {},
    }) + "\n")
    _write_private(dest / "settings.json", json.dumps({
        "roots": ["~/Projects"],
        "excludeRepos": [],
        "sources": {"files": True, "git": True, "agents": False},
        "agentCounterLens": False,
        "slotMinutes": 30,
    }, indent=2) + "\n")


def _launch() -> int:
    home = Path(tempfile.mkdtemp(prefix="garden-preview-"))
    state = home / ".local" / "state" / "omarchy" / "garden"
    for parent in (home / ".local", home / ".local" / "state", home / ".local" / "state" / "omarchy", state):
        _chmod_dir(parent)
    write_fixture(state)
    shell_root = Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy")) / "shell"
    commons = shell_root / "Commons"
    ui = shell_root / "Ui"
    if not commons.is_dir() or not ui.is_dir():
        print("Omarchy shell Ui was not found. Set OMARCHY_PATH.", file=sys.stderr)
        return 1
    app = Path(tempfile.mkdtemp(prefix="garden-preview-shell-"))
    (app / "Commons").symlink_to(commons)
    (app / "Ui").symlink_to(ui)
    (app / "garden").symlink_to(ROOT)
    (app / "shell.qml").write_text(SHELL_QML, encoding="utf-8")
    print(f"Fixture state: {state}", file=sys.stderr)
    print("Close the Garden window when the screenshot is done.", file=sys.stderr)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["GARDEN_PREVIEW"] = "1"
    env.setdefault("QT_QPA_PLATFORM", "wayland")
    os.execvpe("quickshell", ["quickshell", "-p", str(app)], env)
    return 1


def main(argv: list[str]) -> int:
    if "--write" in argv:
        index = argv.index("--write")
        if index + 1 >= len(argv):
            print("Pass a directory after --write.", file=sys.stderr)
            return 2
        write_fixture(Path(argv[index + 1]))
        return 0
    if "--launch" in argv or argv == []:
        return _launch()
    print("Pass --write DIR or --launch.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
