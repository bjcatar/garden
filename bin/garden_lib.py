"""Garden activity math, settings, and scan coverage.

Path validation checks directories. The coverage functions do not start processes or read files.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional, Sequence, Set

SLOT_MINUTES = 30
SLOTS_PER_DAY = 24 * 60 // SLOT_MINUTES  # 48
HEATMAP_FRESH_SECONDS = 15 * 60
SCAN_INTERVAL_S = HEATMAP_FRESH_SECONDS
SCAN_GAP_SLACK_S = 120
MAX_FILE_BYTES = 2 * 1024 * 1024
CODE_SUFFIXES = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".qml", ".rs", ".go", ".c", ".h", ".cpp",
    ".java", ".kt", ".rb", ".php", ".swift", ".cs", ".sh", ".zsh", ".bash", ".md",
    ".json", ".toml", ".yml", ".yaml", ".css", ".html", ".vue", ".svelte", ".sql",
    ".graphql", ".ipynb",
}
CODE_BASENAMES = frozenset({
    "Makefile",
    "GNUmakefile",
    "Dockerfile",
    "Containerfile",
    "Justfile",
})
DEFAULT_IGNORE_SUBJECT = r"^vault backup:"
DEFAULT_SETTINGS: Dict[str, Any] = {
    "roots": ["~/Projects"],
    "excludeRepos": [],
    "ignoreSubject": DEFAULT_IGNORE_SUBJECT,
    "authorEmails": [],
    "repoEmails": {},
    "sources": {"files": True, "git": True, "agents": False},
    "agentCounterLens": False,
    "slotMinutes": SLOT_MINUTES,
}


def event_slot(day: str, hour: int, minute: int, source: str = "", slot_minutes: int = SLOT_MINUTES) -> tuple:
    index = (hour * 60 + minute) // slot_minutes
    return (day, index)


def union_slots(slots: Iterable[tuple]) -> Set[tuple]:
    return set(slots)


def hours_active(slot_count: int, slot_minutes: int = SLOT_MINUTES) -> float:
    return slot_count * slot_minutes / 60.0


def day_level(slot_count: int) -> int:
    n = int(slot_count or 0)
    if n <= 0:
        return 0
    if n <= 1:
        return 1
    if n <= 3:
        return 2
    if n <= 7:
        return 3
    return 4


def ignore_subject(subject: str, pattern: str = DEFAULT_IGNORE_SUBJECT) -> bool:
    try:
        return bool(re.search(pattern, subject or "", re.I))
    except re.error:
        return False


def author_ok(email: str, allowed: Sequence[str]) -> bool:
    if not allowed:
        return False
    needle = (email or "").strip().lower()
    if not needle:
        return False
    return needle in {e.strip().lower() for e in allowed if e and str(e).strip()}


def git_signal_enabled(settings: Dict[str, Any]) -> bool:
    sources = settings.get("sources") or {}
    if sources.get("git") is False:
        return False
    return bool(settings.get("authorEmails"))


HARD_SKIP_NOTE = "Build and dependency folders are skipped by the scanner. They are not mutes."


@dataclass(frozen=True)
class RootDecision:
    """Accept stores an absolute path. Home and reject leave stored and display empty."""

    kind: Literal["accept", "home", "reject"]
    stored: str
    display: str
    token: str
    offers: tuple[tuple[str, str], ...]

    @property
    def ok(self) -> bool:
        return self.kind == "accept"


def _with_home_prefix(text: str, prefix: str, home: Path) -> Optional[Path]:
    if text == prefix:
        return home
    for sep in ("/", os.sep):
        marker = prefix + sep
        if text.startswith(marker):
            rest = text[len(marker):].lstrip("/\\")
            return home / rest if rest else home
    return None


def expand_root(raw: str, home: Path) -> Path:
    """Map a leading $HOME, ${HOME}, or ~ onto home. Leave other variables alone."""
    text = "" if raw is None else str(raw).strip()
    base = Path(home)
    for prefix in ("${HOME}", "$HOME"):
        mapped = _with_home_prefix(text, prefix, base)
        if mapped is not None:
            return mapped
    if text == "~":
        return base
    if text.startswith("~/") or (os.sep != "/" and text.startswith("~" + os.sep)):
        rest = text[2:] if text.startswith("~/") else text[1 + len(os.sep):]
        rest = rest.lstrip("/\\")
        return base / rest if rest else base
    if text.startswith("~"):
        return Path(text).expanduser()
    path = Path(text)
    if path.is_absolute():
        return path
    return base / text


def display_path(path: str | Path, home: Path) -> str:
    home_s = str(home)
    rel = str(path)
    if rel.startswith(home_s + os.sep):
        return "~" + rel[len(home_s):]
    return rel


def _classify(raw: str, home: Path) -> RootDecision:
    text = "" if raw is None else str(raw).strip()
    if not text:
        return RootDecision("reject", "", "", "empty", ())
    try:
        expanded = expand_root(text, home).resolve()
        resolved_home = Path(home).resolve()
    except (OSError, RuntimeError, ValueError):
        return RootDecision("reject", "", "", "missing", ())
    if expanded == resolved_home:
        return RootDecision("home", "", "", "home", ())
    if not expanded.exists():
        return RootDecision("reject", "", "", "missing", ())
    if not expanded.is_dir():
        return RootDecision("reject", "", "", "not-directory", ())
    try:
        expanded.relative_to(resolved_home)
    except ValueError:
        return RootDecision("reject", "", "", "outside-home", ())
    stored = str(expanded)
    return RootDecision("accept", stored, display_path(stored, resolved_home), "", ())


def _pin_name() -> str:
    roots = DEFAULT_SETTINGS.get("roots") or []
    if not roots:
        return ""
    return Path(str(roots[0])).name


def _direct_offers(home: Path) -> tuple[tuple[str, str], ...]:
    pin = _pin_name()
    found: List[tuple[str, str, str]] = []
    try:
        children = list(Path(home).iterdir())
    except OSError:
        return ()
    for child in children:
        name = child.name
        if not name or name.startswith("."):
            continue
        try:
            decision = _classify(str(child), home)
        except (OSError, RuntimeError, ValueError):
            continue
        if not decision.ok:
            continue
        found.append((name, decision.stored, decision.display))
    found.sort(key=lambda row: (row[0] != pin, row[0].casefold()))
    return tuple((stored, display) for name, stored, display in found)


def root_decision(raw: str, *, home: Optional[Path] = None) -> RootDecision:
    base = Path.home() if home is None else Path(home)
    decision = _classify(raw, base)
    if decision.kind != "home":
        return decision
    try:
        resolved_home = base.resolve()
    except (OSError, RuntimeError, ValueError):
        return RootDecision("home", "", "", "home", ())
    return RootDecision("home", "", "", "home", _direct_offers(resolved_home))


def validate_root(raw: str) -> bool:
    return root_decision(raw).ok


def repo_muted(label: str, path: str, name: str, exclude: Sequence[str]) -> bool:
    for item in exclude:
        if item in (label, path, name):
            return True
    return False


def manifest_version(manifest: Optional[Mapping[str, Any]]) -> str:
    if not isinstance(manifest, Mapping):
        return ""
    version = manifest.get("version")
    if isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version):
        return version
    return ""


def _copy_settings(settings: Mapping[str, Any]) -> Dict[str, Any]:
    data = dict(settings)
    roots = data.get("roots")
    data["roots"] = list(roots) if isinstance(roots, list) else []
    exclude = data.get("excludeRepos")
    if isinstance(exclude, list):
        data["excludeRepos"] = list(exclude)
    sources = data.get("sources")
    if isinstance(sources, dict):
        data["sources"] = dict(sources)
    repo_emails = data.get("repoEmails")
    if isinstance(repo_emails, dict):
        data["repoEmails"] = {
            str(key): list(value) if isinstance(value, list) else value
            for key, value in repo_emails.items()
        }
    return data


def _same_directory(left: str, right: str, home: Path) -> bool:
    try:
        a = expand_root(left, home).resolve()
        b = expand_root(right, home).resolve()
        return a == b and a.is_dir()
    except (OSError, RuntimeError, ValueError):
        return False


def apply_add_root(settings: Mapping[str, Any], raw: str, *, home: Path) -> Dict[str, Any]:
    data = _copy_settings(settings)
    roots = data["roots"]
    text = "" if raw is None else str(raw)
    decision = root_decision(text, home=home)
    if not decision.ok:
        return data
    stripped = text.strip()
    if text in roots or stripped in roots:
        return data
    for existing in roots:
        existing_text = str(existing)
        if existing_text == decision.stored or _same_directory(existing_text, text, home):
            return data
    roots.append(decision.stored)
    data["roots"] = roots
    return data


def apply_remove_root(settings: Mapping[str, Any], raw: str, *, home: Path) -> Dict[str, Any]:
    data = _copy_settings(settings)
    text = "" if raw is None else str(raw)
    try:
        expanded = str(expand_root(text, home))
    except (OSError, RuntimeError, ValueError):
        expanded = ""
    kept: List[Any] = []
    for existing in data["roots"]:
        existing_text = str(existing)
        if existing_text == text or (expanded and existing_text == expanded):
            continue
        if text and _same_directory(existing_text, text, home):
            continue
        kept.append(existing)
    data["roots"] = kept
    return data


def apply_mute(settings: Mapping[str, Any], raw: str, mute: bool) -> Dict[str, Any]:
    data = _copy_settings(settings)
    exclude = data.get("excludeRepos")
    items = [str(item) for item in exclude] if isinstance(exclude, list) else []
    text = "" if raw is None else str(raw)
    if mute:
        if text.strip() and text not in items:
            items.append(text)
    else:
        items = [item for item in items if item != text]
    data["excludeRepos"] = items
    return data


def _clean_emails(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    emails: List[str] = []
    seen: Set[str] = set()
    for item in raw:
        text = str(item).strip()
        key = text.lower()
        if not text or "@" not in text or key in seen:
            continue
        seen.add(key)
        emails.append(text)
    return emails


def apply_repo_emails(settings: Mapping[str, Any], repo: str, emails: Sequence[str]) -> Dict[str, Any]:
    """Store author emails for one repo. An empty list removes that override."""
    data = _copy_settings(settings)
    current = data.get("repoEmails")
    stored = dict(current) if isinstance(current, dict) else {}
    text = "" if repo is None else str(repo).strip()
    cleaned = _clean_emails(list(emails))
    if not text:
        data["repoEmails"] = stored
        return data
    if cleaned:
        stored[text] = cleaned
    else:
        stored.pop(text, None)
    data["repoEmails"] = stored
    return data


def apply_ignore_subject(settings: Mapping[str, Any], pattern: str) -> Dict[str, Any]:
    data = _copy_settings(settings)
    text = "" if pattern is None else str(pattern).strip()
    if text:
        data["ignoreSubject"] = text
    return data


def path_under_roots(raw: str, roots: Sequence[str], home: Path) -> Optional[Path]:
    """Resolve raw and require it to stay inside a configured root.

    Symlinks are resolved before the check. The home directory itself is rejected.
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        return None
    base_home = Path(home)
    try:
        target = expand_root(text, base_home).resolve()
        resolved_home = base_home.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if target == resolved_home:
        return None
    for root in roots:
        try:
            base = expand_root(str(root), base_home).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if base == resolved_home:
            continue
        try:
            target.relative_to(base)
        except ValueError:
            continue
        return target
    return None


def ledger_event_matches_repo(event: Mapping[str, Any], target: Path, home: Path) -> bool:
    repo = event.get("repo")
    if not isinstance(repo, str):
        return False
    text = repo.strip()
    if not text:
        return False
    if text in {display_path(target, home), str(target)}:
        return True
    try:
        return expand_root(text, home).resolve() == target
    except (OSError, RuntimeError, ValueError):
        return False


def forget_ledger_text(text: str, target: Path, home: Path) -> tuple[str, int]:
    """Drop ledger lines for target. Malformed lines stay. Returns text and a removed count."""
    kept: List[str] = []
    removed = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        if isinstance(event, dict) and ledger_event_matches_repo(event, target, home):
            removed += 1
            continue
        kept.append(line)
    body = ("\n".join(kept) + "\n") if kept else ""
    return body, removed


def _repo_bits(repo: Mapping[str, Any]) -> tuple[str, str, str, str]:
    path = str(repo.get("path") or "")
    name = str(repo.get("name") or "")
    if not name and path:
        name = Path(path).name
    label = str(repo.get("label") or "")
    shown = label if label else path
    return label, path, name, shown


def settings_sheet(
    settings: Mapping[str, Any],
    repos: Sequence[Mapping[str, Any]],
    manifest: Optional[Mapping[str, Any]],
    *,
    home: Path,
    force_offers: bool = False,
    author_emails: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    raw = dict(settings) if isinstance(settings, Mapping) else None
    normalized = normalize_settings(raw)
    base = Path(home)
    roots_out: List[Dict[str, Any]] = []
    any_ok = False
    for stored in normalized.get("roots") or []:
        stored_text = str(stored)
        decision = root_decision(stored_text, home=base)
        any_ok = any_ok or decision.ok
        roots_out.append({
            "stored": stored_text,
            "display": decision.display,
            "ok": decision.ok,
            "token": decision.token,
        })
    if force_offers or not any_ok:
        try:
            offers = _direct_offers(base.resolve())
        except (OSError, RuntimeError, ValueError):
            offers = ()
    else:
        offers = ()
    exclude = [str(item) for item in (normalized.get("excludeRepos") or [])]
    repo_rows = [repo for repo in (repos or []) if isinstance(repo, Mapping)]
    mutes: List[Dict[str, Any]] = []
    for item in exclude:
        hits: List[str] = []
        for repo in repo_rows:
            label, path, name, shown = _repo_bits(repo)
            if repo_muted(label, path, name, [item]) and shown:
                hits.append(shown)
        mutes.append({"stored": item, "hits": hits})
    open_repos: List[str] = []
    for repo in repo_rows:
        label, path, name, shown = _repo_bits(repo)
        if shown and not repo_muted(label, path, name, exclude):
            open_repos.append(shown)
    pattern = str(normalized.get("ignoreSubject") or DEFAULT_IGNORE_SUBJECT)
    if author_emails is None:
        emails = [str(item).strip() for item in (normalized.get("authorEmails") or []) if str(item).strip()]
    else:
        emails = [str(item).strip() for item in author_emails if str(item).strip()]
    repo_email_rows: List[Dict[str, Any]] = []
    raw_repo_emails = normalized.get("repoEmails") or {}
    if isinstance(raw_repo_emails, dict):
        for key in sorted(raw_repo_emails):
            values = raw_repo_emails[key]
            if not isinstance(values, list):
                continue
            repo_email_rows.append({
                "repo": str(key),
                "emails": [str(item) for item in values if str(item).strip()],
            })
    return {
        "version": manifest_version(manifest),
        "roots": roots_out,
        "offers": [{"stored": stored, "display": display} for stored, display in offers],
        "mutes": mutes,
        "openRepos": open_repos,
        "subject": {"pattern": pattern, "isDefault": pattern == DEFAULT_IGNORE_SUBJECT},
        "hardSkipNote": HARD_SKIP_NOTE,
        "authorEmails": emails,
        "repoEmails": repo_email_rows,
        "agentCounterLens": normalized.get("agentCounterLens") is True,
        "agentsCollecting": (normalized.get("sources") or {}).get("agents") is True,
    }


def normalize_settings(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    data = dict(DEFAULT_SETTINGS)
    data["sources"] = dict(DEFAULT_SETTINGS["sources"])
    if not isinstance(raw, dict):
        return data
    if "roots" in raw:
        if isinstance(raw["roots"], list):
            data["roots"] = [str(x) for x in raw["roots"] if str(x).strip()]
        else:
            data["roots"] = []
    if "excludeRepos" in raw and isinstance(raw["excludeRepos"], list):
        data["excludeRepos"] = [str(x) for x in raw["excludeRepos"]]
    if isinstance(raw.get("ignoreSubject"), str) and raw["ignoreSubject"]:
        data["ignoreSubject"] = raw["ignoreSubject"]
    if "authorEmails" in raw and isinstance(raw["authorEmails"], list):
        data["authorEmails"] = [str(x).strip() for x in raw["authorEmails"] if str(x).strip()]
    repo_emails = raw.get("repoEmails")
    cleaned_repo_emails: Dict[str, List[str]] = {}
    if isinstance(repo_emails, dict):
        for key, value in repo_emails.items():
            name = str(key).strip()
            emails = _clean_emails(value)
            if name and emails:
                cleaned_repo_emails[name] = emails
    data["repoEmails"] = cleaned_repo_emails
    if isinstance(raw.get("sources"), dict):
        for key in ("files", "git", "agents"):
            if key in raw["sources"]:
                data["sources"][key] = bool(raw["sources"][key])
    data["agentCounterLens"] = raw.get("agentCounterLens") is True
    data["slotMinutes"] = SLOT_MINUTES
    return data


def apply_agent_counter_lens(settings: Mapping[str, Any], enabled: bool) -> Dict[str, Any]:
    data = _copy_settings(normalize_settings(settings))
    data["agentCounterLens"] = enabled is True
    return data


def timestamp_slot(ts: float, slot_minutes: int = SLOT_MINUTES) -> tuple:
    local = datetime.fromtimestamp(ts)
    day = local.strftime("%Y-%m-%d")
    return event_slot(day, local.hour, local.minute, slot_minutes=slot_minutes)


def file_since_ts(last_sample: float, midnight: float) -> float:
    """Never jump to midnight if we already sampled yesterday evening."""
    if last_sample > 0:
        return float(last_sample)
    return float(midnight)


def _failed_under(label: str, failed: str) -> bool:
    if failed == label:
        return True
    if not label:
        return False
    return failed.startswith(label.rstrip("/") + "/")


def label_file_since(state: ScanState, label: str, midnight: float) -> float:
    since = file_since_ts(state.file_cursor, midnight)
    for name, start in state.file_retries:
        if start < since and _failed_under(label, name):
            since = start
    return since


def _file_retries(raw: Any) -> tuple[tuple[str, float], ...]:
    if not isinstance(raw, list):
        return ()
    found: dict[str, float] = {}
    for pair in raw:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        label, start = pair
        if not isinstance(label, str) or not label or not _is_num(start):
            continue
        start = float(start)
        previous = found.get(label)
        if previous is None or start < previous:
            found[label] = start
    return tuple(sorted(found.items()))


def is_code_file(path: Path) -> bool:
    if path.suffix.lower() in CODE_SUFFIXES:
        return True
    return path.name in CODE_BASENAMES


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _monday_on_or_before(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _fmt_hhmm(total_minutes: int) -> str:
    total_minutes = max(0, min(24 * 60, int(total_minutes)))
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def collect_review(days: Sequence[Dict[str, Any]], today: date, min_active_days: int = 7) -> Optional[Dict[str, Any]]:
    """Encouragement payload, or None until there are enough lit days."""
    by_day: Dict[str, Set[int]] = {}
    for row in days:
        iso = str(row.get("day") or "")
        slots = row.get("slots") or ()
        if not iso:
            continue
        cleaned = {int(s) for s in slots if isinstance(s, int) or (isinstance(s, str) and str(s).isdigit())}
        if cleaned:
            by_day.setdefault(iso, set()).update(cleaned)
    if len(by_day) < min_active_days:
        return None

    weekday_hits = [0] * 7
    slot_hits: Dict[int, int] = {}
    for iso, slots in by_day.items():
        try:
            d = date.fromisoformat(iso)
        except ValueError:
            continue
        weekday_hits[d.weekday()] += 1
        for slot in slots:
            slot_hits[slot] = slot_hits.get(slot, 0) + 1

    peak_wd = max(range(7), key=lambda i: (weekday_hits[i], -i))
    peak_slot = max(slot_hits, key=lambda s: (slot_hits[s], -s))
    this_mon = _monday_on_or_before(today)
    last_mon = this_mon - timedelta(days=7)

    def slots_between(start: date, end: date) -> int:
        n = 0
        cursor = start
        while cursor < end:
            n += len(by_day.get(cursor.isoformat(), ()))
            cursor += timedelta(days=1)
        return n

    slots_this = slots_between(this_mon, this_mon + timedelta(days=7))
    h_this = hours_active(slots_this)
    h_last = hours_active(slots_between(last_mon, this_mon))
    start_m = peak_slot * SLOT_MINUTES
    wd = WEEKDAYS[peak_wd]
    sentence = (
        f"{week_clause(slots_this)}. "
        f"You show up on {wd}s. Around {_fmt_hhmm(start_m)}–{_fmt_hhmm(start_m + SLOT_MINUTES)}."
    )
    return {
        "peakWeekday": wd,
        "peakSlot": peak_slot,
        "hoursThisWeek": h_this,
        "hoursLastWeek": h_last,
        "sentence": sentence,
        "activeDays": len(by_day),
    }


def retain_events(events: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return list(events)


LEDGER_KEEP_DAYS = 365


def ledger_keep_start(today: date) -> date:
    """First local day kept in the ledger. The span through today is 365 days."""
    if isinstance(today, datetime) or not isinstance(today, date):
        raise TypeError("today must be a date")
    return today - timedelta(days=LEDGER_KEEP_DAYS - 1)


def cap_ledger_text(text: str, limit: int) -> tuple[str, bool]:
    """Keep the newest lines that fit in limit bytes. The bool is true when lines were dropped."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit")
    raw = (text or "").encode("utf-8")
    if len(raw) <= limit:
        return text or "", False
    tail = raw[-limit:]
    newline = tail.find(b"\n")
    if newline >= 0:
        tail = tail[newline + 1:]
    body = tail.decode("utf-8", errors="replace")
    if body and not body.endswith("\n"):
        body += "\n"
    return body, True


EMAIL_GAP_HINT = "commits by a different address aren't counted, add it in Settings"


def attach_email_hints(activity: Dict[str, Any], labels: Sequence[str]) -> None:
    """Mark projects whose commits were skipped. The hint does not include an address."""
    if not isinstance(activity, dict) or not labels:
        return
    projects = activity.get("projects")
    if not isinstance(projects, list):
        projects = []
        activity["projects"] = projects
    by_name: Dict[str, Dict[str, Any]] = {}
    for project in projects:
        if isinstance(project, dict) and isinstance(project.get("name"), str):
            by_name[project["name"]] = project
    for label in labels:
        if not isinstance(label, str) or not label:
            continue
        project = by_name.get(label)
        if project is None:
            project = {
                "name": label,
                "touched": "",
                "windows": [],
                "recentCommits": [],
                "thisWeek": False,
            }
            projects.append(project)
            by_name[label] = project
        project["emailHint"] = EMAIL_GAP_HINT


def compact_ledger_text(text: str, cutoff: date) -> str:
    """Drop events before cutoff. Malformed lines stay. A second call returns the same text."""
    cutoff_iso = cutoff.isoformat()
    kept: List[str] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        day = event.get("day") if isinstance(event, dict) else None
        if isinstance(day, str) and day < cutoff_iso:
            continue
        kept.append(line)
    return ("\n".join(kept) + "\n") if kept else ""


def reflog_action(subject: str) -> str:
    text = (subject or "").strip()
    if not text:
        return ""
    head = text.split(":", 1)[0].split()
    word = head[0].lower() if head else ""
    if word in ("checkout", "pull", "rebase"):
        return word
    return ""


def parse_reflog(text: str, repo: str) -> Dict[tuple, str]:
    """Map (repo, day, slot) to checkout, pull, or rebase. The first action in a slot wins."""
    marks: Dict[tuple, str] = {}
    for line in (text or "").splitlines():
        if "\t" not in line:
            continue
        stamp, subject = line.split("\t", 1)
        found = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}):(\d{2})", stamp)
        if not found:
            continue
        action = reflog_action(subject)
        if not action:
            continue
        day = found.group(1)
        slot = event_slot(day, int(found.group(2)), int(found.group(3)))[1]
        key = (repo, day, slot)
        if key not in marks:
            marks[key] = action
    return marks


_OBSERVED = ("file",)
_KINDS = ("file", "git", "agent")
_WEEKDAY_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WEEK_COMMIT_CAP = 8
_PROJECT_COMMIT_CAP = 5
_PROJECT_WINDOW_CAP = 8


def _clock(slot: int) -> str:
    return _fmt_hhmm(slot * SLOT_MINUTES)


def _clock_end(slot: int) -> str:
    return _fmt_hhmm((slot + 1) * SLOT_MINUTES)


def _parse_event(raw: Any) -> Optional[tuple]:
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind not in _KINDS:
        return None
    day = raw.get("day")
    if not isinstance(day, str):
        return None
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return None
    slot = raw.get("slot")
    if isinstance(slot, bool) or not isinstance(slot, int):
        return None
    if slot < 0 or slot >= SLOTS_PER_DAY:
        return None
    repo = raw.get("repo")
    repo_name = repo.strip() if isinstance(repo, str) else ""
    digest = raw.get("hash")
    subject = raw.get("subject")
    raw_path = raw.get("path")
    path = raw_path.strip().replace("\\", "/") if isinstance(raw_path, str) else ""
    raw_mtime = raw.get("mtime")
    mtime = None
    if isinstance(raw_mtime, (int, float)) and not isinstance(raw_mtime, bool):
        mtime = float(raw_mtime)
    return (
        when,
        slot,
        kind,
        repo_name,
        digest.strip() if isinstance(digest, str) else "",
        subject.strip() if isinstance(subject, str) else "",
        path,
        mtime,
    )


def _windows_for(day: date, slot_kinds: Dict[int, Set[str]]) -> List[Dict[str, Any]]:
    if not slot_kinds:
        return []
    ordered = sorted(slot_kinds)
    runs: List[tuple] = []
    start = prev = ordered[0]
    kinds = set(slot_kinds[start])
    for slot in ordered[1:]:
        if slot == prev + 1:
            prev = slot
            kinds.update(slot_kinds[slot])
            continue
        runs.append((start, prev, kinds))
        start = prev = slot
        kinds = set(slot_kinds[slot])
    runs.append((start, prev, kinds))
    windows = []
    for start_slot, end_slot, run_kinds in runs:
        windows.append({
            "day": day.isoformat(),
            "weekday": _WEEKDAY_SHORT[day.weekday()],
            "startSlot": start_slot,
            "endSlot": end_slot,
            "label": f"{_clock(start_slot)}-{_clock_end(end_slot)}",
            "sources": [kind for kind in _KINDS if kind in run_kinds],
        })
    return windows


def _deduped_commits(rows: Sequence[tuple]) -> List[tuple]:
    by_hash: Dict[str, tuple] = {}
    loose: List[tuple] = []
    for row in rows:
        if row[2] != "git":
            continue
        digest = row[4]
        if not digest:
            loose.append(row)
            continue
        previous = by_hash.get(digest)
        if previous is None or (row[0], row[1]) >= (previous[0], previous[1]):
            by_hash[digest] = row
    commits = list(by_hash.values()) + loose
    commits.sort(key=lambda row: (row[0], row[1], row[4]), reverse=True)
    return commits


def _commit_payload(row: tuple) -> Dict[str, Any]:
    return {
        "day": row[0].isoformat(),
        "slot": row[1],
        "label": _clock(row[1]),
        "hash": row[4],
        "subject": row[5],
        "repo": row[3],
    }


def _same_run(left: Dict[str, Set[str]], right: Dict[str, Set[str]]) -> bool:
    return left["projects"] == right["projects"] and left["sources"] == right["sources"]


def _keep_file(kept: Optional[tuple], slot: int, cell: Mapping[str, Any]) -> Optional[tuple]:
    remembered = cell["file"]
    if remembered is None:
        return kept
    order, path, repo = remembered
    if kept is not None and (kept[0], kept[1]) >= (slot, order):
        return kept
    return (slot, order, path, repo)


def _week_spans(rows: Sequence[tuple], week_start: date, today: date) -> List[Dict[str, Any]]:
    by_day: Dict[date, Dict[int, Dict[str, Any]]] = {}
    for order, (when, slot, kind, repo, _digest, _subject, path, *_rest) in enumerate(rows):
        if when < week_start or when > today:
            continue
        cell = by_day.setdefault(when, {}).setdefault(
            slot, {"projects": set(), "sources": set(), "file": None}
        )
        cell["sources"].add(kind)
        if repo:
            cell["projects"].add(repo)
        if kind == "file" and path:
            remembered = cell["file"]
            if remembered is None or order > remembered[0]:
                cell["file"] = (order, path, repo)
    spans: List[Dict[str, Any]] = []
    for when in sorted(by_day):
        ordered = sorted(by_day[when])
        start = prev = ordered[0]
        current = by_day[when][start]
        winner = _keep_file(None, start, current)
        for slot in ordered[1:]:
            cell = by_day[when][slot]
            if slot == prev + 1 and _same_run(current, cell):
                prev = slot
                winner = _keep_file(winner, slot, cell)
                continue
            spans.append(_span_payload(when, start, prev, current, winner))
            start = prev = slot
            current = cell
            winner = _keep_file(None, slot, cell)
        spans.append(_span_payload(when, start, prev, current, winner))
    return spans


def _span_payload(
    when: date,
    start_slot: int,
    end_slot: int,
    cell: Mapping[str, Any],
    winner: Optional[tuple],
) -> Dict[str, Any]:
    projects = sorted(cell["projects"])
    file_label = ""
    if winner is not None:
        _slot, _order, path, repo = winner
        file_label = f"{repo}/{path}" if len(projects) > 1 and repo else path
    return {
        "day": when.isoformat(),
        "weekday": _WEEKDAY_SHORT[when.weekday()],
        "startSlot": start_slot,
        "endSlot": end_slot,
        "label": f"{_clock(start_slot)}-{_clock_end(end_slot)}",
        "projects": projects,
        "sources": [kind for kind in _KINDS if kind in cell["sources"]],
        "fileLabel": file_label,
    }


def _attach_also(projects: List[Dict[str, Any]], rows: Sequence[tuple]) -> None:
    present: Dict[tuple, Set[str]] = {}
    for when, slot, _kind, repo, _digest, _subject, _path, *_rest in rows:
        if repo:
            present.setdefault((when, slot), set()).add(repo)
    for project in projects:
        for window in project["windows"]:
            when = date.fromisoformat(window["day"])
            others: Set[str] = set()
            for slot in range(window["startSlot"], window["endSlot"] + 1):
                others.update(present.get((when, slot), ()))
            others.discard(project["name"])
            window["also"] = sorted(others)


def _touch_path(rows: Sequence[tuple], last: tuple) -> str:
    """Keep a path a later commit would blank while a span at or before it still names the file."""
    if last[2] == "file":
        return last[6]
    last_key = (last[0], last[1])
    kept = ""
    for span in _week_spans(rows, date.min, date.max):
        label = span["fileLabel"]
        if not label:
            continue
        end = (date.fromisoformat(span["day"]), span["endSlot"])
        if end <= last_key:
            kept = label
    return kept


def _later_touch(row: tuple, last: Optional[tuple]) -> bool:
    """Same day and slot: the later mtime wins when both rows have one. Otherwise listing order wins."""
    if last is None:
        return True
    if (row[0], row[1]) != (last[0], last[1]):
        return (row[0], row[1]) > (last[0], last[1])
    row_m = row[7] if len(row) > 7 else None
    last_m = last[7] if len(last) > 7 else None
    if (
        isinstance(row_m, float)
        and isinstance(last_m, float)
        and row_m != last_m
    ):
        return row_m > last_m
    return True


def _project_payload(name: str, rows: Sequence[tuple], limit_windows: Optional[int]) -> Dict[str, Any]:
    by_day: Dict[date, Dict[int, Set[str]]] = {}
    active_days: Set[date] = set()
    last: Optional[tuple] = None
    for row in rows:
        when, slot, kind, _repo, _digest, _subject, _path, *_rest = row
        by_day.setdefault(when, {}).setdefault(slot, set()).add(kind)
        if kind in _OBSERVED:
            active_days.add(when)
        if _later_touch(row, last):
            last = row
    windows: List[Dict[str, Any]] = []
    for when in sorted(by_day):
        windows.extend(_windows_for(when, by_day[when]))
    if limit_windows is not None and len(windows) > limit_windows:
        windows = windows[-limit_windows:]
    touched = last or rows[0]
    return {
        "name": name,
        "daysActive": len(active_days),
        "lastTouched": {
            "day": touched[0].isoformat(),
            "slot": touched[1],
            "label": _clock(touched[1]),
            "path": _touch_path(rows, touched),
        },
        "windows": windows,
        "recentCommits": [_commit_payload(row) for row in _deduped_commits(rows)[:_PROJECT_COMMIT_CAP]],
    }


_DOT = " \u00b7 "


def _hour_text(hours: float) -> str:
    whole = int(hours)
    if hours == whole:
        return str(whole)
    return str(hours)


def _day_caption(day: Mapping[str, Any]) -> str:
    if day.get("future"):
        return ""
    coverage = day.get("coverage") or ""
    observed = day.get("observedSlots") or 0
    if coverage in ("unknown", "gap"):
        return ""
    if coverage == "sampled" and observed <= 0:
        return ""
    if coverage and coverage not in ("observed", "empty", "sampled"):
        return ""
    if observed <= 0:
        return ""
    return _hour_text(hours_active(observed))


def _window_line(item: Mapping[str, Any]) -> str:
    sources = list(item.get("sources") or [])
    line = f"{item.get('weekday') or ''} {item.get('label') or ''}"
    names = list(item.get("projects") or [])
    if names:
        line += _DOT + ", ".join(names)
    file_label = item.get("fileLabel") or ""
    if file_label:
        line += _DOT + file_label
    if len(sources) == 1 and sources[0] == "git":
        line += _DOT + "commit only"
    elif not names and "agent" in sources:
        line += _DOT + "agent"
    also = list(item.get("also") or [])
    if also:
        line += _DOT + "also " + ", ".join(also)
    return line


def _commit_line(item: Mapping[str, Any]) -> str:
    bits = [item.get("subject") or item.get("hash") or "commit"]
    if item.get("repo"):
        bits.append(item["repo"])
    if item.get("label"):
        bits.append(item["label"])
    return _DOT.join(bits)


def _touched_line(project: Mapping[str, Any]) -> str:
    touched = project.get("lastTouched")
    if not touched:
        return ""
    when = f"Last touched {touched.get('day') or ''} {touched.get('label') or ''}"
    if touched.get("path"):
        when += _DOT + touched["path"]
    days = project.get("daysActive") or 0
    if not days:
        return when
    noun = "day" if days == 1 else "days"
    return f"{when}{_DOT}{days} {noun} active"


def _week_headline(days_active: int, machine_hours: float) -> str:
    if days_active == 0 and machine_hours == 0:
        return "No observed time on this machine this week"
    noun = "day" if days_active == 1 else "days"
    return f"{days_active} {noun} active{_DOT}{_hour_text(machine_hours)}h on this machine"


def shown_week_start(today: date, anchor: Optional[date] = None) -> date:
    """Monday of the week to show. A later anchor stays on the week that contains today."""
    if isinstance(today, datetime) or not isinstance(today, date):
        raise TypeError("today must be a date")
    chosen = today if anchor is None else anchor
    if isinstance(chosen, datetime) or not isinstance(chosen, date):
        raise TypeError("week_of must be a date")
    if chosen > today:
        chosen = today
    return _monday_on_or_before(chosen)


def _activity_rows(
    events: Optional[Iterable[Any]],
    today: date,
    coverage: Optional[Dict[str, str]],
) -> List[tuple]:
    rows: List[tuple] = []
    for raw in events or []:
        parsed = _parse_event(raw)
        if parsed is None or parsed[0] > today:
            continue
        if isinstance(coverage, dict) and coverage.get(parsed[0].isoformat()) == "unknown":
            continue
        rows.append(parsed)
    return rows


def summarize_activity(
    events: Optional[Iterable[Any]],
    today: date,
    coverage: Optional[Dict[str, str]] = None,
    week_of: Optional[date] = None,
    parsed_rows: Optional[Sequence[tuple]] = None,
) -> Dict[str, Any]:
    """This week and projects from ledger events.

    machineHours counts each observed half-hour once.
    Project windows may overlap that total. They are not added into it.
    week_of selects an earlier week. It cannot move past the week that contains today.
    """
    if isinstance(today, datetime) or not isinstance(today, date):
        raise TypeError("today must be a date")
    week_start = shown_week_start(today, week_of)
    week_end = week_start + timedelta(days=6)
    week_limit = min(week_end, today)
    rows = list(parsed_rows) if parsed_rows is not None else _activity_rows(events, today, coverage)

    by_repo: Dict[str, List[tuple]] = {}
    for row in rows:
        if row[3]:
            by_repo.setdefault(row[3], []).append(row)

    def in_week(when: date) -> bool:
        return week_start <= when <= week_limit

    observed: Set[tuple] = set()
    day_slots: Dict[date, Set[int]] = {}
    day_commits: Dict[date, List[tuple]] = {}
    day_projects: Dict[date, Set[str]] = {}
    for row in rows:
        when, slot, kind, repo, _digest, _subject, _path, *_rest = row
        if repo:
            day_projects.setdefault(when, set()).add(repo)
        if kind == "git":
            day_commits.setdefault(when, []).append(row)
        if kind in _OBSERVED and in_week(when):
            observed.add((when, slot))
            day_slots.setdefault(when, set()).add(slot)

    days_out = []
    for offset in range(7):
        when = week_start + timedelta(days=offset)
        future = when > today
        entry: Dict[str, Any] = {
            "date": when.isoformat(),
            "weekday": _WEEKDAY_SHORT[when.weekday()],
            "future": future,
            "observedSlots": 0 if future else len(day_slots.get(when, ())),
            "commits": 0 if future else len(_deduped_commits(day_commits.get(when, ()))),
            "projects": [] if future else sorted(day_projects.get(when, ())),
        }
        if not future and isinstance(coverage, dict):
            label = coverage.get(when.isoformat())
            if isinstance(label, str) and label:
                entry["coverage"] = label
        entry["caption"] = _day_caption(entry)
        days_out.append(entry)

    week_rows = [row for row in rows if in_week(row[0])]
    week_names = sorted({row[3] for row in week_rows if row[3]})
    week_projects = [
        _project_payload(name, [row for row in by_repo[name] if in_week(row[0])], None)
        for name in week_names
    ]
    week_projects.sort(
        key=lambda item: (item["lastTouched"]["day"], item["lastTouched"]["slot"]),
        reverse=True,
    )

    projects = [_project_payload(name, by_repo[name], _PROJECT_WINDOW_CAP) for name in sorted(by_repo)]
    projects.sort(
        key=lambda item: (item["lastTouched"]["day"], item["lastTouched"]["slot"]),
        reverse=True,
    )
    for item in projects:
        item["thisWeek"] = any(in_week(row[0]) for row in by_repo[item["name"]])
    _attach_also(week_projects, rows)
    _attach_also(projects, rows)

    spans = _week_spans(rows, week_start, week_limit)
    for span in spans:
        span["line"] = _window_line(span)
    recent = [_commit_payload(row) for row in _deduped_commits(week_rows)[:_WEEK_COMMIT_CAP]]
    for item in recent:
        item["line"] = _commit_line(item)
    for project in week_projects:
        project["touched"] = _touched_line(project)
        for window in project["windows"]:
            window["line"] = _window_line(window)
    for project in projects:
        project["touched"] = _touched_line(project)
        for window in project["windows"]:
            window["line"] = _window_line(window)
        for item in project["recentCommits"]:
            item["line"] = _commit_line(item)

    days_active = sum(1 for day in days_out if day["observedSlots"] > 0)
    machine_hours = hours_active(len(observed))
    coverage_counts: Dict[str, int] = {}
    for day in days_out:
        if day.get("future"):
            continue
        label = day.get("coverage")
        if isinstance(label, str) and label:
            coverage_counts[label] = coverage_counts.get(label, 0) + 1

    def week_note(report: Dict[str, Any]) -> str:
        blocks = [
            "# This week",
            f"{report['start']} to {report['end']}",
            report["headline"],
            report["overlap"],
            "## Days",
        ]
        day_lines = []
        for day in report["days"]:
            caption = day["caption"]
            if caption:
                day_lines.append(f"{day['weekday']} {day['date']}. {caption}h")
            else:
                day_lines.append(f"{day['weekday']} {day['date']}.")
        blocks.append("\n".join(day_lines))
        counts = report.get("coverage")
        if isinstance(counts, dict) and counts:
            bits = [f"{counts[key]} {key}" for key in sorted(counts)]
            blocks.append("Coverage: " + ", ".join(bits))
        if report["spans"]:
            blocks.append("## Windows")
            blocks.append("\n".join(span["line"] for span in report["spans"]))
        if report["recentCommits"]:
            blocks.append("## Recent commits")
            blocks.append("\n".join(item["line"] for item in report["recentCommits"]))
        if report["projects"]:
            blocks.append("## Projects")
            for project in report["projects"]:
                blocks.append(f"### {project['name']}")
                lines = [project["touched"]]
                lines.extend(window["line"] for window in project["windows"])
                blocks.append("\n".join(lines))
        blocks.append("## Note")
        return "\n\n".join(blocks) + "\n\n"

    def week_copy_hint(report: Dict[str, Any]) -> str:
        bits = ["Days"]
        project_count = len(report["projects"])
        commit_count = len(report["recentCommits"])
        if project_count == 1:
            bits.append("1 project")
        elif project_count > 1:
            bits.append(f"{project_count} projects")
        if commit_count == 1:
            bits.append("1 recent commit")
        elif commit_count > 1:
            bits.append(f"{commit_count} recent commits")
        bits.append("a blank Note" if not report.get("note") else "a note")
        if len(bits) == 2:
            detail = f"{bits[0]} and {bits[1]}"
        else:
            detail = ", ".join(bits[:-1]) + ", and " + bits[-1]
        return f"Markdown note. {report['start']} to {report['end']}. {detail}."

    week = {
        "start": week_start.isoformat(),
        "end": week_end.isoformat(),
        "daysActive": days_active,
        "machineSlots": len(observed),
        "machineHours": machine_hours,
        "headline": _week_headline(days_active, machine_hours),
        "overlap": "Project windows overlap. They are not added into hours on this machine.",
        "days": days_out,
        "spans": spans,
        "projects": week_projects,
        "recentCommits": recent,
    }
    if coverage_counts:
        week["coverage"] = coverage_counts
    week["markdown"] = week_note(week)
    week["copyHint"] = week_copy_hint(week)
    week["resume"] = resume_markdown(week)
    return {"week": week, "projects": projects}


def earlier_weeks(
    events: Optional[Iterable[Any]],
    today: date,
    coverage: Optional[Dict[str, str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Week reports before the current week, keyed by Monday, within the year window."""
    current = shown_week_start(today)
    cursor = _monday_on_or_before(today - timedelta(days=364))
    rows = _activity_rows(events, today, coverage)
    found: Dict[str, Dict[str, Any]] = {}
    while cursor < current:
        week = summarize_activity(None, today, coverage, week_of=cursor, parsed_rows=rows)["week"]
        found[week["start"]] = week
        cursor += timedelta(days=7)
    return found


def apply_week_note(week: Mapping[str, Any], note: str) -> Dict[str, Any]:
    """Fill ## Note from a local note. An empty note restores the blank section."""
    updated = dict(week)
    markdown = updated.get("markdown")
    if not isinstance(markdown, str):
        return updated
    marker = "\n## Note\n"
    at = markdown.rfind(marker)
    if at < 0:
        return updated
    base = markdown[:at] + "\n## Note\n\n"
    text = (note or "").strip()
    hint = updated.get("copyHint")
    if isinstance(hint, str):
        hint = hint.replace("a note", "a blank Note")
    if not text:
        updated.pop("note", None)
        updated["markdown"] = base
        if isinstance(hint, str):
            updated["copyHint"] = hint
        return updated
    updated["note"] = text
    updated["markdown"] = base + text + "\n"
    if isinstance(hint, str):
        updated["copyHint"] = hint.replace("a blank Note", "a note")
    return updated


def normalize_notes(raw: Any) -> Dict[str, Dict[str, str]]:
    weeks: Dict[str, str] = {}
    days: Dict[str, str] = {}
    if isinstance(raw, dict):
        for key, bucket in (("weeks", weeks), ("days", days)):
            source = raw.get(key)
            if not isinstance(source, dict):
                continue
            for day, note in source.items():
                if not isinstance(day, str) or not isinstance(note, str):
                    continue
                try:
                    date.fromisoformat(day)
                except ValueError:
                    continue
                text = note.strip()
                if text:
                    bucket[day] = text
    return {"weeks": weeks, "days": days}


def note_week_key(day: date) -> str:
    return _monday_on_or_before(day).isoformat()


def left_off_line(name: str, branch: str, dirty: int) -> str:
    parts = [name, branch]
    count = int(dirty or 0)
    if count > 0:
        parts.append(f"{count} uncommitted")
    return _DOT.join(part for part in parts if part)


def attach_left_off(activity: Dict[str, Any], statuses: Mapping[str, Any]) -> None:
    """Add branch and dirty count to projects. Missing git status is skipped."""
    if not isinstance(activity, dict):
        return

    def paint(projects: Any) -> None:
        if not isinstance(projects, list):
            return
        for project in projects:
            if not isinstance(project, dict):
                continue
            status = statuses.get(project.get("name") or "")
            if not status:
                continue
            branch, dirty = status
            if not branch:
                continue
            project["branch"] = branch
            project["dirty"] = int(dirty or 0)
            project["leftOff"] = left_off_line(str(project.get("name") or ""), branch, int(dirty or 0))

    paint(activity.get("projects"))
    week = activity.get("week")
    if isinstance(week, dict):
        paint(week.get("projects"))
        week["resume"] = resume_markdown(week)


def week_markdown(week: Mapping[str, Any]) -> str:
    text = week.get("markdown") if isinstance(week, Mapping) else None
    if isinstance(text, str) and text.startswith("# This week\n"):
        return text
    return ""


def heatmap_is_fresh(
    snap: Mapping[str, Any],
    now: datetime,
    *,
    fresh_seconds: int = HEATMAP_FRESH_SECONDS,
) -> bool:
    raw = snap.get("generatedAt") if isinstance(snap, Mapping) else None
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        generated = datetime.fromisoformat(raw.strip())
    except ValueError:
        return False
    if generated.tzinfo is not None or now.tzinfo is not None:
        return False
    age = (now - generated).total_seconds()
    if age < -60:
        return False
    if generated.date() != now.date():
        return False
    if shown_week_start(generated.date()) != shown_week_start(now.date()):
        return False
    return age <= fresh_seconds


def week_summary(week: Mapping[str, Any]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "range": {"start": week.get("start"), "end": week.get("end")},
        "daysActive": week.get("daysActive", 0),
    }
    if "machineSlots" in week:
        summary["machineSlots"] = week["machineSlots"]
    if "machineHours" in week:
        summary["machineHours"] = week["machineHours"]
    projects_out: List[Dict[str, Any]] = []
    for project in week.get("projects") or []:
        if not isinstance(project, Mapping):
            continue
        item: Dict[str, Any] = {"name": project.get("name") or ""}
        if "daysActive" in project:
            item["daysActive"] = project["daysActive"]
        item["lastTouched"] = dict(project["lastTouched"]) if isinstance(project.get("lastTouched"), Mapping) else {}
        item["windows"] = [
            _window_fields(window)
            for window in (project.get("windows") or [])
            if isinstance(window, Mapping)
        ]
        projects_out.append(item)
    summary["projects"] = projects_out
    commits = [
        _commit_fields(item)
        for item in (week.get("recentCommits") or [])
        if isinstance(item, Mapping)
    ]
    if commits:
        summary["recentCommits"] = commits
    counts = week.get("coverage")
    if isinstance(counts, dict) and counts:
        summary["coverage"] = {str(key): int(counts[key]) for key in sorted(counts)}
    return summary


def resume_markdown(week: Mapping[str, Any]) -> str:
    blocks = [
        "# Resume",
        f"{week.get('start') or ''} to {week.get('end') or ''}",
    ]
    headline = week.get("headline")
    if isinstance(headline, str) and headline:
        blocks.append(headline)
    project_lines: List[str] = []
    for project in week.get("projects") or []:
        if not isinstance(project, Mapping):
            continue
        name = str(project.get("name") or "")
        left = project.get("leftOff")
        if isinstance(left, str) and left:
            project_lines.append(left)
        touched = project.get("touched") if isinstance(project.get("touched"), str) else ""
        if not touched:
            touched = _touched_line(project)
        head = f"{name}{_DOT}{touched}" if name and touched else (name or touched)
        if head:
            project_lines.append(head)
        for window in project.get("windows") or []:
            if not isinstance(window, Mapping):
                continue
            line = window.get("line") if isinstance(window.get("line"), str) and window.get("line") else _window_line(window)
            if line:
                project_lines.append(line)
    if project_lines:
        blocks.append("## Projects\n" + "\n".join(project_lines))
    commit_lines: List[str] = []
    for item in week.get("recentCommits") or []:
        if not isinstance(item, Mapping):
            continue
        line = item.get("line") if isinstance(item.get("line"), str) and item.get("line") else _commit_line(item)
        commit_lines.append(line)
    if commit_lines:
        blocks.append("## Recent commits\n" + "\n".join(commit_lines))
    return "\n\n".join(blocks) + "\n"


def _window_fields(window: Mapping[str, Any]) -> Dict[str, Any]:
    kept: Dict[str, Any] = {}
    for key in ("day", "weekday", "label", "startSlot", "endSlot", "sources", "also"):
        if key in window:
            kept[key] = window[key]
    return kept


def _commit_fields(item: Mapping[str, Any]) -> Dict[str, Any]:
    kept: Dict[str, Any] = {}
    for key in ("day", "slot", "label", "hash", "subject", "repo"):
        if key in item:
            kept[key] = item[key]
    return kept


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MARKS = ("off", "ok", "failed")
_SOURCE_ORDER = ("files", "git", "agents")
_SOURCE_TITLE = {"files": "Files", "git": "Git", "agents": "Agents"}


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _local_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts)


def _pretty(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {_MONTHS[day.month - 1]} {day.day}, {day.year}"


def _ampm(when: datetime) -> str:
    hour = when.hour
    meridiem = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{when.minute:02d} {meridiem}"


def _stamp(ts: float) -> str:
    when = _local_dt(ts)
    return f"{_pretty(when.date())}, {_ampm(when)}"


def _day_bounds(day: date) -> tuple[float, float]:
    start = datetime.combine(day, datetime.min.time()).timestamp()
    end = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()
    return start, end


def _merge_spans(spans: Sequence[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    ordered = sorted((start, end) for start, end in spans if end > start)
    merged: List[tuple[float, float]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    return tuple(merged)


def _clip_span(start: float, end: float, day_start: float, day_end: float) -> tuple[float, float] | None:
    clipped_start = day_start if start < day_start else start
    clipped_end = day_end if end > day_end else end
    if clipped_end <= clipped_start:
        return None
    return clipped_start, clipped_end


def _span_text(start: float, end: float, day_end: float) -> str:
    start_text = _ampm(_local_dt(start))
    end_text = "midnight" if end == day_end else _ampm(_local_dt(end))
    return f"{start_text} to {end_text}"


def _sampled_count_phrase(slot_count: int) -> str:
    """"1 half-hour sampled" or "N half-hours sampled". slot_count below 1 is a caller bug."""
    if slot_count < 1:
        raise ValueError("slot_count")
    if slot_count == 1:
        return "1 half-hour sampled"
    return f"{slot_count} half-hours sampled"


def _event_key(event: Mapping[str, Any]) -> tuple | None:
    kind = event.get("type")
    if kind == "git":
        digest = event.get("hash")
        if not isinstance(digest, str) or not digest:
            return None
        return ("git", digest)
    if kind == "file":
        repo = event.get("repo")
        path = event.get("path")
        day = event.get("day")
        slot = event.get("slot")
        if repo is None or path is None or day is None or slot is None:
            return None
        return ("file", repo, path, day, slot)
    if kind == "agent":
        agent = event.get("agent")
        day = event.get("day")
        slot = event.get("slot")
        if agent is None or day is None or slot is None:
            return None
        return ("agent", agent, day, slot)
    return None


def _agent_pairs(raw: Mapping[str, int] | None) -> tuple[tuple[str, int], ...]:
    if not raw:
        return ()
    pairs = [
        (key, value)
        for key, value in raw.items()
        if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool)
    ]
    pairs.sort(key=lambda item: item[0])
    return tuple(pairs)


def _blank_state() -> "ScanState":
    return ScanState(
        first_sample_at=None,
        file_cursor=0,
        file_windows=(),
        files_ok_at=None,
        git_ok_at=None,
        agents_ok_at=None,
        last_attempt_at=None,
        last_files=None,
        last_git=None,
        last_agents=None,
        agent_counts=(),
    )


def _forward(previous: float | None, now: float) -> float:
    if previous is None or now >= previous:
        return now
    return previous


def _probe_mark(probe: "Probe") -> Literal["off", "ok", "failed"]:
    if isinstance(probe, ProbeOff):
        return "off"
    if isinstance(probe, ProbeOk):
        return "ok"
    if isinstance(probe, ProbeFailed):
        return "failed"
    raise TypeError(type(probe).__name__)


def _probe_events(probe: "Probe") -> tuple[Mapping[str, Any], ...]:
    if isinstance(probe, (ProbeOk, ProbeFailed)):
        return tuple(probe.events)
    return ()


@dataclass(frozen=True)
class ProbeOff:
    """The source is disabled, or it is enabled and there is nothing to walk."""


@dataclass(frozen=True)
class ProbeOk:
    """Every walked target finished, or the failures are named on paths.

    An empty event tuple is a successful look. paths names roots that did not
    finish when other roots did.
    """

    events: tuple[Mapping[str, Any], ...] = ()
    agent_counts: Mapping[str, int] | None = None
    paths: tuple[str, ...] = ()
    agent_count_day: str | None = None


@dataclass(frozen=True)
class ProbeFailed:
    """Every walked target failed. events are whatever finished before the failure. paths names the roots."""

    events: tuple[Mapping[str, Any], ...] = ()
    paths: tuple[str, ...] = ()


Probe = ProbeOff | ProbeOk | ProbeFailed


@dataclass(frozen=True)
class FileWindow:
    """One file-walk interval [start, end). recovered is a gap filled in later."""

    start: float
    end: float
    kind: Literal["sampled", "recovered"] = "sampled"

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError("file window end must be greater than start")
        if self.kind not in ("sampled", "recovered"):
            raise ValueError("file window kind")


def _spans_local_days(start: float, end: float) -> bool:
    """True when [start, end) covers two local dates. An end on midnight stays on the day it closes."""
    if end <= start:
        return False
    return _local_dt(start).date() != _local_dt(end - 0.001).date()


def _coerce_runs(runs: Sequence[float] | None) -> tuple[float, ...]:
    if not runs:
        return ()
    found = sorted(float(item) for item in runs if _is_num(item) and float(item) > 0)
    unique: List[float] = []
    for item in found:
        if unique and item - unique[-1] < 1:
            continue
        unique.append(item)
    return tuple(unique)


def _trim_runs(runs: Sequence[float], now: float) -> tuple[float, ...]:
    cutoff = now - 366 * 24 * 60 * 60
    return tuple(item for item in _coerce_runs(runs) if item >= cutoff)


def reconcile_file_windows(
    windows: Sequence[FileWindow],
    runs: Sequence[float] | None = None,
    interval: float = SCAN_INTERVAL_S,
    slack: float = SCAN_GAP_SLACK_S,
) -> tuple[FileWindow, ...]:
    """A sampled window that crosses midnight needs a scan run for the time it claims.

    Runs prove the stretches that were actually scanned. A gap longer than the
    timer interval becomes recovered, except the last interval before the next
    run. With no runs, only that trailing interval stays sampled.
    """
    points = _coerce_runs(runs)
    limit = interval + slack
    pieces: List[FileWindow] = []
    for window in windows:
        if window.kind != "sampled" or not _spans_local_days(window.start, window.end):
            pieces.append(window)
            continue
        pieces.extend(_split_sampled_window(window, points, interval, limit))
    return merge_windows(pieces)


def _split_sampled_window(
    window: FileWindow,
    runs: Sequence[float],
    interval: float,
    limit: float,
) -> tuple[FileWindow, ...]:
    marks = [item for item in runs if window.start < item <= window.end]
    if not marks or marks[-1] < window.end:
        marks.append(window.end)
    cursor = window.start
    covered = True
    for run in marks:
        if run - cursor > limit:
            covered = False
            break
        cursor = run
    if covered:
        return (FileWindow(window.start, window.end, "sampled"),)
    cursor = window.start
    pieces: List[FileWindow] = []
    for run in marks:
        if run <= cursor:
            continue
        if run - cursor <= limit:
            pieces.append(FileWindow(cursor, run, "sampled"))
        else:
            sampled_from = max(cursor, run - interval)
            if sampled_from > cursor:
                pieces.append(FileWindow(cursor, sampled_from, "recovered"))
            if run > sampled_from:
                pieces.append(FileWindow(sampled_from, run, "sampled"))
        cursor = run
    return tuple(pieces)


def _finished_scan_message(message: str) -> bool:
    return "Finished " in message and "Garden activity scan" in message


def parse_journal_runs(text: str) -> tuple[float, ...]:
    """Timestamps of successful garden-scan.service finishes, in seconds.

    Accepts journalctl JSON and short-unix lines. Failed starts are ignored.
    """
    found: List[float] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            message = row.get("MESSAGE")
            if not isinstance(message, str) or not _finished_scan_message(message):
                continue
            stamp = row.get("__REALTIME_TIMESTAMP")
            if isinstance(stamp, str) and stamp.isdigit():
                found.append(int(stamp) / 1_000_000)
            elif _is_num(stamp):
                found.append(float(stamp) / 1_000_000)
            continue
        stamp, _, rest = line.partition(" ")
        if stamp.isdigit() and _finished_scan_message(rest):
            found.append(float(stamp))
    return _coerce_runs(found)


def journal_since(raw: Mapping[str, Any] | None) -> float | None:
    """Earliest start of a multi-day sampled window, for a journal query."""
    if not isinstance(raw, Mapping):
        return None
    windows = raw.get("fileWindows")
    if not isinstance(windows, list):
        return None
    earliest: float | None = None
    for pair in windows:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        if len(pair) > 2 and pair[2] == "recovered":
            continue
        if not _is_num(pair[0]) or not _is_num(pair[1]):
            continue
        start, end = float(pair[0]), float(pair[1])
        if not _spans_local_days(start, end):
            continue
        earliest = start if earliest is None or start < earliest else earliest
    return earliest


def stored_window_needs_journal(raw: Mapping[str, Any] | None) -> bool:
    """A multi-day sampled window with no stored runs still needs the scan journal."""
    if not isinstance(raw, Mapping) or raw.get("scanRuns"):
        return False
    windows = raw.get("fileWindows")
    if not isinstance(windows, list):
        return False
    for pair in windows:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        if len(pair) > 2 and pair[2] == "recovered":
            continue
        if not _is_num(pair[0]) or not _is_num(pair[1]):
            continue
        if _spans_local_days(float(pair[0]), float(pair[1])):
            return True
    return False


def merge_windows(windows: Sequence[FileWindow]) -> tuple[FileWindow, ...]:
    """Merge overlapping windows of the same kind. Sampled and recovered stay apart."""
    buckets: Dict[str, List[tuple[float, float]]] = {"sampled": [], "recovered": []}
    for window in windows:
        kind = "recovered" if window.kind == "recovered" else "sampled"
        buckets[kind].append((window.start, window.end))
    merged: List[FileWindow] = []
    for kind, spans in buckets.items():
        merged.extend(FileWindow(start, end, kind) for start, end in _merge_spans(spans))
    merged.sort(key=lambda window: (window.start, window.kind))
    return tuple(merged)


def extend_file_windows(
    windows: Sequence[FileWindow],
    since: float,
    now: float,
    midnight: float,
) -> tuple[FileWindow, ...]:
    """A gap before today's midnight is recovered. The walk on the scan day stays sampled."""
    added = list(windows)
    if since < midnight:
        added.append(FileWindow(since, now, "recovered"))
    live_start = since if since > midnight else midnight
    if now > live_start:
        added.append(FileWindow(live_start, now, "sampled"))
    return merge_windows(added)


@dataclass(frozen=True)
class ScanState:
    first_sample_at: float | None
    file_cursor: float
    file_windows: tuple[FileWindow, ...]
    files_ok_at: float | None
    git_ok_at: float | None
    agents_ok_at: float | None
    last_attempt_at: float | None
    last_files: Literal["off", "ok", "failed"] | None
    last_git: Literal["off", "ok", "failed"] | None
    last_agents: Literal["off", "ok", "failed"] | None
    agent_counts: tuple[tuple[str, int], ...]
    file_failures: tuple[str, ...] = ()
    agent_count_day: str | None = None
    file_retries: tuple[tuple[str, float], ...] = ()
    scan_runs: tuple[float, ...] = ()

    def to_json(self) -> dict[str, Any]:
        """state.json object. Omits lastSampleAt and seenGit."""
        payload: dict[str, Any] = {
            "fileCursor": self.file_cursor,
            "fileWindows": [
                [window.start, window.end, "recovered"] if window.kind == "recovered" else [window.start, window.end]
                for window in self.file_windows
            ],
            "okAt": {
                "files": self.files_ok_at,
                "git": self.git_ok_at,
                "agents": self.agents_ok_at,
            },
            "agentCounts": {key: value for key, value in self.agent_counts},
        }
        if self.file_failures:
            payload["fileFailures"] = list(self.file_failures)
        if self.file_retries:
            payload["fileRetries"] = [[label, start] for label, start in self.file_retries]
        if self.agent_count_day:
            payload["agentCountDay"] = self.agent_count_day
        if self.scan_runs:
            payload["scanRuns"] = list(self.scan_runs)
        if self.first_sample_at is not None:
            payload = {"firstSampleAt": self.first_sample_at, **payload}
        if (
            self.last_attempt_at is not None
            and self.last_files in _MARKS
            and self.last_git in _MARKS
            and self.last_agents in _MARKS
        ):
            payload["lastAttempt"] = {
                "at": self.last_attempt_at,
                "files": self.last_files,
                "git": self.last_git,
                "agents": self.last_agents,
            }
        return payload


@dataclass(frozen=True)
class ScanPlan:
    """Ledger rows still absent, and the state to rename into place."""

    events_to_append: tuple[Mapping[str, Any], ...]
    state: ScanState


@dataclass(frozen=True)
class DayCoverage:
    day: str
    coverage: Literal["unknown", "gap", "sampled", "git-history-only", "recovered"]
    observed_slots: int
    observed_slot_indexes: tuple[int, ...]
    slots: int
    slot_indexes: tuple[int, ...]
    commits: int
    files: int
    agents: int
    repos: tuple[str, ...]
    by_slot: dict[str, Any]
    intervals: tuple[tuple[float, float], ...]
    read_at: float | None
    paint: Literal["dim", "pale", "lit", "blank", "recovered"]
    label: str
    headline: str
    agent_slots: tuple[int, ...] = ()

    def as_heatmap_day(self, *, agent_lens: bool = False) -> dict[str, Any]:
        """heatmap.json day. Omits intervals and read_at."""
        payload = {
            "slots": self.slots,
            "commits": self.commits,
            "files": self.files,
            "agents": self.agents,
            "repos": list(self.repos),
            "coverage": self.coverage,
            "slotIndexes": list(self.slot_indexes),
            "observedSlotIndexes": list(self.observed_slot_indexes),
            "bySlot": self.by_slot,
            "observedSlots": self.observed_slots,
            "paint": self.paint,
            "label": self.label,
            "headline": self.headline,
            "hover": day_hover(self, agent_lens=agent_lens),
        }
        if agent_lens and self.agent_slots:
            payload["agentSlots"] = list(self.agent_slots)
        return payload


def process_failed(returncode: int | None, failure: str | None) -> bool:
    """Exit 0 and failure None is success, including empty stdout. Any other result failed."""
    if failure is not None:
        return True
    if returncode is None:
        return True
    return returncode != 0


def _probe_paths(probe: Probe) -> tuple[str, ...]:
    if isinstance(probe, (ProbeOk, ProbeFailed)):
        return tuple(path for path in probe.paths if path)
    return ()


def combine_file_probes(parts: Sequence[ProbeOk | ProbeFailed]) -> ProbeOk | ProbeFailed:
    """Name a failed root and keep roots that finished.

    Events stay in part order. Every root failed returns ProbeFailed.
    One finished root returns ProbeOk and keeps the failed paths.
    """
    if not parts:
        raise ValueError("combine_file_probes requires at least one probe")
    events: List[Mapping[str, Any]] = []
    paths: List[str] = []
    failed = 0
    for part in parts:
        if isinstance(part, ProbeFailed):
            failed += 1
        elif not isinstance(part, ProbeOk):
            raise TypeError(type(part).__name__)
        events.extend(part.events)
        paths.extend(_probe_paths(part))
    named = tuple(dict.fromkeys(paths))
    if failed and failed == len(parts):
        return ProbeFailed(events=tuple(events), paths=named)
    return ProbeOk(events=tuple(events), paths=named)


def _listed_runs(raw: Mapping[str, Any]) -> tuple[float, ...]:
    listed = raw.get("scanRuns")
    if not isinstance(listed, list):
        return ()
    return tuple(item for item in listed if _is_num(item))


def parse_scan_state(
    raw: Mapping[str, Any] | None,
    runs: Sequence[float] | None = None,
) -> ScanState:
    """Read state.json. firstSampleAt and lastSampleAt never become a window or a success clock."""
    if not isinstance(raw, Mapping):
        return _blank_state()

    if _is_num(raw.get("fileCursor")):
        cursor = float(raw["fileCursor"])
    elif _is_num(raw.get("lastSampleAt")):
        cursor = float(raw["lastSampleAt"])
    else:
        cursor = 0
    if cursor < 0:
        cursor = 0

    parsed_windows: List[FileWindow] = []
    raw_windows = raw.get("fileWindows")
    if isinstance(raw_windows, list):
        for pair in raw_windows:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            if not _is_num(pair[0]) or not _is_num(pair[1]):
                continue
            kind = "recovered" if len(pair) > 2 and pair[2] == "recovered" else "sampled"
            if float(pair[1]) <= float(pair[0]):
                continue
            parsed_windows.append(FileWindow(float(pair[0]), float(pair[1]), kind))
    evidence = runs if runs is not None else _listed_runs(raw)
    newest = cursor
    for window in parsed_windows:
        newest = window.end if window.end > newest else newest
    for item in evidence:
        if _is_num(item) and float(item) > newest:
            newest = float(item)
    kept_runs = _trim_runs(evidence, newest)
    windows = reconcile_file_windows(parsed_windows, kept_runs)

    first = raw.get("firstSampleAt")
    first_sample_at = float(first) if _is_num(first) and float(first) > 0 else None

    files_ok_at = None
    git_ok_at = None
    agents_ok_at = None
    ok_at = raw.get("okAt")
    if isinstance(ok_at, Mapping):
        if _is_num(ok_at.get("files")):
            files_ok_at = float(ok_at["files"])
        if _is_num(ok_at.get("git")):
            git_ok_at = float(ok_at["git"])
        if _is_num(ok_at.get("agents")):
            agents_ok_at = float(ok_at["agents"])

    last_attempt_at = None
    last_files = None
    last_git = None
    last_agents = None
    attempt = raw.get("lastAttempt")
    if isinstance(attempt, Mapping):
        at = attempt.get("at")
        marks = (attempt.get("files"), attempt.get("git"), attempt.get("agents"))
        if _is_num(at) and all(mark in _MARKS for mark in marks):
            last_attempt_at = float(at)
            last_files, last_git, last_agents = marks

    failures: List[str] = []
    raw_failures = raw.get("fileFailures")
    if isinstance(raw_failures, list):
        for item in raw_failures:
            if isinstance(item, str) and item and item not in failures:
                failures.append(item)
    count_day = raw.get("agentCountDay")
    agent_count_day = count_day if isinstance(count_day, str) and count_day else None

    return ScanState(
        first_sample_at=first_sample_at,
        file_cursor=cursor,
        file_windows=windows,
        files_ok_at=files_ok_at,
        git_ok_at=git_ok_at,
        agents_ok_at=agents_ok_at,
        last_attempt_at=last_attempt_at,
        last_files=last_files,
        last_git=last_git,
        last_agents=last_agents,
        agent_counts=_agent_pairs(raw.get("agentCounts") if isinstance(raw.get("agentCounts"), Mapping) else None),
        file_failures=tuple(failures),
        agent_count_day=agent_count_day,
        file_retries=_file_retries(raw.get("fileRetries")),
        scan_runs=kept_runs,
    )


def _file_retries_after(
    retries: tuple[tuple[str, float], ...],
    mark: str,
    failed: Sequence[str],
    since: float,
) -> dict[str, float]:
    current = dict(retries)
    if mark == "off":
        return {}
    if mark != "ok":
        return current
    still_failed = set(failed)
    kept = {label: start for label, start in current.items() if label in still_failed}
    for label in failed:
        if label not in kept:
            kept[label] = since
    return kept


def plan_scan(
    state: ScanState,
    ledger_events: Sequence[Mapping[str, Any]],
    files: Probe,
    git: Probe,
    agents: Probe,
    now: float,
    midnight: float,
) -> ScanPlan:
    since = file_since_ts(state.file_cursor, midnight)
    files_mark = _probe_mark(files)
    git_mark = _probe_mark(git)
    agents_mark = _probe_mark(agents)

    seen = set()
    for event in ledger_events:
        if isinstance(event, Mapping):
            key = _event_key(event)
            if key is not None:
                seen.add(key)
    fresh: List[Mapping[str, Any]] = []
    for probe in (files, git, agents):
        for event in _probe_events(probe):
            if not isinstance(event, Mapping):
                continue
            key = _event_key(event)
            if key is None or key in seen:
                continue
            seen.add(key)
            fresh.append(event)

    file_cursor = state.file_cursor
    file_windows = state.file_windows
    files_ok_at = state.files_ok_at
    git_ok_at = state.git_ok_at
    agents_ok_at = state.agents_ok_at
    agent_counts = state.agent_counts
    file_failures = state.file_failures
    agent_count_day = state.agent_count_day
    scan_runs = state.scan_runs

    if files_mark == "ok":
        files_ok_at = _forward(files_ok_at, now)
        file_failures = _probe_paths(files)
        scan_runs = _trim_runs((*scan_runs, now), now)
        if now > since:
            file_windows = extend_file_windows(file_windows, since, now, midnight)
            file_cursor = now
    elif files_mark == "failed":
        file_failures = _probe_paths(files)
    elif files_mark == "off":
        file_failures = ()
    retries = _file_retries_after(state.file_retries, files_mark, file_failures, since)
    if git_mark == "ok":
        git_ok_at = _forward(git_ok_at, now)
    if agents_mark == "ok" and isinstance(agents, ProbeOk):
        agents_ok_at = _forward(agents_ok_at, now)
        agent_counts = _agent_pairs(agents.agent_counts)
        if agents.agent_count_day:
            agent_count_day = agents.agent_count_day
    elif agents_mark == "off":
        agent_counts = ()
        agent_count_day = None

    first_sample_at = state.first_sample_at
    if first_sample_at is None and "ok" in (files_mark, git_mark, agents_mark):
        first_sample_at = now

    if state.last_attempt_at is None or now >= state.last_attempt_at:
        last_attempt_at: float | None = now
        last_files: Literal["off", "ok", "failed"] | None = files_mark
        last_git: Literal["off", "ok", "failed"] | None = git_mark
        last_agents: Literal["off", "ok", "failed"] | None = agents_mark
    else:
        last_attempt_at = state.last_attempt_at
        last_files = state.last_files
        last_git = state.last_git
        last_agents = state.last_agents

    return ScanPlan(
        events_to_append=tuple(fresh),
        state=ScanState(
            first_sample_at=first_sample_at,
            file_cursor=file_cursor,
            file_windows=file_windows,
            files_ok_at=files_ok_at,
            git_ok_at=git_ok_at,
            agents_ok_at=agents_ok_at,
            last_attempt_at=last_attempt_at,
            last_files=last_files,
            last_git=last_git,
            last_agents=last_agents,
            agent_counts=agent_counts,
            file_failures=file_failures,
            agent_count_day=agent_count_day,
            file_retries=tuple(sorted(retries.items())),
            scan_runs=scan_runs,
        ),
    )


def _empty_tally() -> Dict[str, Any]:
    return {
        "slots": set(),
        "obs": set(),
        "git_slots": set(),
        "commits": 0,
        "files": set(),
        "agents": 0,
        "agent_slots": set(),
        "repos": set(),
        "by_slot": {},
    }


def _tally_events(events: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    days: Dict[str, Dict[str, Any]] = {}
    for event in events:
        if not isinstance(event, Mapping):
            continue
        day = event.get("day")
        if not isinstance(day, str) or not day:
            continue
        bucket = days.setdefault(day, _empty_tally())
        slot = event.get("slot")
        if isinstance(slot, int) and not isinstance(slot, bool):
            kind = event.get("type")
            if kind == "agent":
                bucket["agents"] += 1
                bucket["agent_slots"].add(slot)
            else:
                bucket["slots"].add(slot)
                info = bucket["by_slot"].setdefault(slot, {"git": 0, "file": set(), "repos": set()})
                if kind == "git":
                    bucket["git_slots"].add(slot)
                    bucket["commits"] += 1
                    info["git"] += 1
                elif kind == "file":
                    bucket["obs"].add(slot)
                    path = event.get("path") or ""
                    if path:
                        key = f"{event.get('repo') or ''}:{path}"
                        bucket["files"].add(key)
                        info["file"].add(key)
                repo = event.get("repo")
                if isinstance(repo, str) and repo:
                    info["repos"].add(repo)
        repo = event.get("repo")
        if isinstance(repo, str) and repo:
            bucket["repos"].add(repo)
    return days


def _first_local_day(state: ScanState) -> date | None:
    if state.first_sample_at is not None:
        return _local_dt(state.first_sample_at).date()
    if state.file_windows:
        return _local_dt(min(window.start for window in state.file_windows)).date()
    return None


def _clipped_spans(
    windows: Sequence[FileWindow],
    day_start: float,
    day_end: float,
) -> tuple[tuple[float, float], ...]:
    clipped = []
    for window in windows:
        piece = _clip_span(window.start, window.end, day_start, day_end)
        if piece is not None:
            clipped.append(piece)
    return _merge_spans(clipped)


def _span_length(spans: Sequence[tuple[float, float]]) -> float:
    return sum(end - start for start, end in spans)


def _uncovered_length(
    holes: Sequence[tuple[float, float]],
    cover: Sequence[tuple[float, float]],
) -> float:
    """Seconds of holes that cover does not overlap. Both sequences are sorted and merged."""
    total = 0.0
    for start, end in holes:
        cursor = start
        for left, right in cover:
            if right <= cursor:
                continue
            if left >= end:
                break
            if left > cursor:
                total += min(left, end) - cursor
            cursor = right if right > cursor else cursor
            if cursor >= end:
                break
        if cursor < end:
            total += end - cursor
    return total


def _day_label(
    pretty: str,
    coverage: str,
    observed: int,
    intervals: tuple[tuple[float, float], ...],
    read_at: float | None,
    day_start: float,
    day_end: float,
    scanned_earlier: bool = False,
) -> str:
    if coverage == "unknown":
        return f"{pretty} · not monitored yet"
    if coverage == "gap":
        return f"{pretty} · no successful scan"
    if coverage == "git-history-only":
        return f"{pretty} · git history only, may not have happened on this PC"
    later = read_at is not None and read_at > day_end
    if observed > 0:
        label = f"{pretty} · {_sampled_count_phrase(observed)}"
        if later:
            label += f" · read {_stamp(read_at)}"
        return label
    full_day = (
        len(intervals) == 1
        and intervals[0][0] == day_start
        and intervals[0][1] == day_end
        and later
    )
    if coverage == "recovered":
        spans = ", ".join(_span_text(start, end, day_end) for start, end in intervals)
        if full_day:
            label = f"{pretty} · no file changes still on disk · read {_stamp(read_at)}"
        else:
            label = f"{pretty} · no file changes still on disk · {spans}"
            if intervals and intervals[0][0] > day_start and not scanned_earlier:
                label += f" · before {_ampm(_local_dt(intervals[0][0]))} was not sampled"
            if later:
                label += f" · read {_stamp(read_at)}"
        return label
    if full_day:
        return f"{pretty} · no file changes still on disk · sampled {_stamp(read_at)}"
    noun = "windows" if len(intervals) > 1 else "window"
    spans = ", ".join(_span_text(start, end, day_end) for start, end in intervals)
    label = f"{pretty} · no file changes in the sampled {noun} · {spans}"
    if intervals and intervals[0][0] > day_start:
        label += f" · before {_ampm(_local_dt(intervals[0][0]))} was not sampled"
    if later:
        label += f" · read {_stamp(read_at)}"
    return label


def _day_headline(coverage: str, observed: int) -> str:
    if coverage == "unknown":
        return "Not monitored yet"
    if coverage == "gap":
        return "No successful scan today"
    if coverage == "git-history-only":
        return "Git history only today"
    if coverage == "recovered":
        return "No file changes still on disk today"
    if observed <= 0:
        return "No file changes in the sampled window today"
    if observed == 1:
        return "1 half-hour sampled on this machine today"
    return f"{observed} half-hours sampled on this machine today"


def _paint(coverage: str, observed: int) -> Literal["dim", "pale", "lit", "blank", "recovered"]:
    if coverage == "recovered":
        return "recovered"
    if coverage == "git-history-only":
        return "pale"
    if coverage == "sampled" and observed > 0:
        return "lit"
    if coverage == "sampled":
        return "blank"
    return "dim"


def _move_clause(by_slot: Mapping[str, Any]) -> str:
    seen: List[str] = []
    for info in by_slot.values():
        if not isinstance(info, Mapping):
            continue
        move = info.get("move")
        if isinstance(move, str) and move and move not in seen:
            seen.append(move)
    return ", ".join(seen)


def cover_days(
    events: Sequence[Mapping[str, Any]],
    state: ScanState,
    start: date,
    end: date,
    moves: Optional[Mapping[tuple, str]] = None,
) -> dict[str, DayCoverage]:
    """Every local day from start through end. Only end gets a headline. Bounds are local midnights."""
    tallies = _tally_events(events)
    first_day = _first_local_day(state)
    covered: dict[str, DayCoverage] = {}
    day = start
    while day <= end:
        iso = day.isoformat()
        day_start, day_end = _day_bounds(day)
        hits = [window for window in state.file_windows if window.start < day_end and window.end > day_start]
        live = [window for window in hits if window.kind != "recovered"]
        recovered_hits = [window for window in hits if window.kind == "recovered"]
        read_at = max((window.end for window in hits), default=None)
        live_spans = _clipped_spans(live, day_start, day_end)
        recovered_spans = _clipped_spans(recovered_hits, day_start, day_end)
        sampled_seconds = _span_length(live_spans)
        hole = _uncovered_length(recovered_spans, live_spans)
        bucket = tallies.get(iso) or _empty_tally()
        observed_indexes = tuple(sorted(bucket["obs"]))
        slot_indexes = tuple(sorted(bucket["slots"]))
        observed = len(observed_indexes)
        demote = hole > sampled_seconds and hole > SCAN_INTERVAL_S
        if observed:
            coverage = "sampled"
            intervals = live_spans or recovered_spans
        elif bucket["git_slots"]:
            coverage = "git-history-only"
            intervals = live_spans or recovered_spans
        elif demote:
            coverage = "recovered"
            intervals = recovered_spans
        elif live:
            coverage = "sampled"
            intervals = live_spans
        elif recovered_hits:
            coverage = "recovered"
            intervals = recovered_spans
        elif first_day is None or day < first_day:
            coverage = "unknown"
            intervals = ()
        else:
            coverage = "gap"
            intervals = ()
        by_slot = {}
        for index, info in sorted(bucket["by_slot"].items()):
            entry: Dict[str, Any] = {
                "git": info["git"],
                "file": len(info["file"]),
                "repos": sorted(info["repos"]),
            }
            if moves:
                for repo in entry["repos"]:
                    action = moves.get((repo, iso, index))
                    if action:
                        entry["move"] = action
                        break
            by_slot[str(index)] = entry
        pretty = _pretty(day)
        label = _day_label(
            pretty, coverage, observed, intervals, read_at, day_start, day_end,
            scanned_earlier=bool(live) and coverage == "recovered",
        )
        move_label = _move_clause(by_slot)
        if move_label:
            label = f"{label} · {move_label}"
        covered[iso] = DayCoverage(
            day=iso,
            coverage=coverage,
            observed_slots=observed,
            observed_slot_indexes=observed_indexes,
            slots=len(slot_indexes),
            slot_indexes=slot_indexes,
            commits=bucket["commits"],
            files=len(bucket["files"]),
            agents=bucket["agents"],
            repos=tuple(sorted(bucket["repos"])),
            by_slot=by_slot,
            intervals=intervals,
            read_at=read_at,
            paint=_paint(coverage, observed),
            label=label,
            headline=_day_headline(coverage, observed) if day == end else "",
            agent_slots=tuple(sorted(bucket["agent_slots"])),
        )
        day += timedelta(days=1)
    return covered


def _files_failed_sentence(paths: Sequence[str]) -> str:
    names = [path for path in paths if path]
    if not names:
        return ""
    if len(names) == 1:
        return f"Files failed in {names[0]}."
    return "Files failed in " + ", ".join(names) + "."


def day_hover(day: DayCoverage, *, agent_lens: bool = False) -> str:
    if day.observed_slots > 0:
        clocks = ", ".join(
            f"{_clock(index)}-{_clock_end(index)}" for index in day.observed_slot_indexes
        )
        text = f"{_sampled_count_phrase(day.observed_slots)} · {clocks}"
        if day.repos:
            text += " · " + ", ".join(day.repos)
    elif day.coverage == "git-history-only":
        text = "git history only"
        if day.repos:
            text += " · " + ", ".join(day.repos)
    elif day.coverage == "sampled":
        text = "no file changes in the sampled window"
    elif day.coverage == "recovered":
        text = "no file changes still on disk"
    elif day.coverage == "gap":
        text = "no successful scan"
    else:
        text = "not monitored yet"
    if agent_lens and day.agent_slots:
        text += " · agent counter moved"
    return text


def scan_header_warning(state: ScanState, timer_enabled: bool) -> str:
    parts: List[str] = []
    if not timer_enabled:
        parts.append("Timer off.")
    marks = (state.last_files, state.last_git, state.last_agents)
    if state.last_attempt_at is not None and all(mark in _MARKS for mark in marks):
        enabled = [(name, mark) for name, mark in zip(_SOURCE_ORDER, marks) if mark != "off"]
        failed = [name for name, mark in enabled if mark == "failed"]
        if enabled and len(failed) == len(enabled):
            parts.append("Last scan failed.")
        elif failed:
            parts.append("Last scan failed for " + ", ".join(failed) + ".")
    failed_files = _files_failed_sentence(state.file_failures)
    if failed_files:
        parts.append(failed_files)
    return " ".join(parts)


def scan_status_text(state: ScanState, timer_enabled: bool) -> str:
    """Settings sentence. The timer clause says enabled or off, and never a cadence."""
    timer = "Timer enabled." if timer_enabled else "Timer off."
    failed_files = _files_failed_sentence(state.file_failures)
    marks = (state.last_files, state.last_git, state.last_agents)
    if state.last_attempt_at is None or any(mark not in _MARKS for mark in marks):
        if failed_files:
            return f"{failed_files} {timer}"
        return f"No successful scan yet. {timer}"
    if all(mark == "off" for mark in marks):
        return f"No successful scan yet. {timer}"

    stamp = _stamp(state.last_attempt_at)
    clocks = {
        "files": state.files_ok_at,
        "git": state.git_ok_at,
        "agents": state.agents_ok_at,
    }
    enabled = [(name, mark) for name, mark in zip(_SOURCE_ORDER, marks) if mark != "off"]

    def clock_sentences(names: Sequence[str]) -> List[str]:
        lines = []
        for name in names:
            ok_at = clocks[name]
            if ok_at is not None:
                lines.append(f"{_SOURCE_TITLE[name]} last ok {_stamp(ok_at)}.")
            elif name == "files":
                lines.append("No successful file scan yet.")
        return lines

    if all(mark == "ok" for _, mark in enabled):
        if failed_files:
            return f"Last scan {stamp}. {failed_files} {timer}"
        return f"Last scan {stamp}. {timer}"

    failed = [name for name, mark in enabled if mark == "failed"]
    if all(mark == "failed" for _, mark in enabled):
        pieces = [f"Last scan failed {stamp}."]
    else:
        parts = ", ".join(f"{name} {mark}" for name, mark in enabled)
        pieces = [f"Last scan {stamp}, partial, {parts}."]
    pieces.extend(clock_sentences(failed))
    if failed_files:
        pieces.append(failed_files)
    pieces.append(timer)
    return " ".join(pieces)


YEAR_SQUARE_NOTE = (
    "A filled square is a day with a file change on this machine. "
    "A pale square was sampled and had no file change. "
    "Dim days were not sampled."
)
_EARLY_YEAR_DAYS = 2


def year_square_note(days: Mapping[str, Any] | None) -> str:
    """Year copy until two days have a sampled file change. Empty once they do."""
    if _observed_file_days(days) < _EARLY_YEAR_DAYS:
        return YEAR_SQUARE_NOTE
    return ""


def _observed_file_days(days: Mapping[str, Any] | None) -> int:
    if not isinstance(days, Mapping):
        return 0
    found = 0
    for row in days.values():
        if not isinstance(row, Mapping):
            continue
        observed = row.get("observedSlots")
        if isinstance(observed, bool) or not isinstance(observed, int):
            continue
        if observed > 0:
            found += 1
    return found


def week_clause(slot_count: int) -> str:
    """Opening clause of the review sentence. slot_count is observed slots, not hours."""
    if slot_count == 0:
        return "No half-hours sampled this week on this Omarchy box"
    if slot_count == 1:
        return "1 half-hour sampled this week on this Omarchy box"
    return f"{slot_count} half-hours sampled this week on this Omarchy box"
