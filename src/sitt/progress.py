"""Progress and gamification: XP, streak, mastery, level and badges.

A student's progress is only a list of events ("solved task P3 with 1 hint on 2026-12-03").
Everything else is *computed* from that list by the pure functions below, so the rules can
change later without losing anyone's data, and everything is easy to test.

    profile, gains = record_solve(profile, "P3", hints=1, today=date.today(), tasks=tasks)
    gains        # [("Solved P3 with 1 hint", 30), ("Daily practice", 20)]
    s = summarize(profile, tasks, date.today())
    s.xp_total, s.streak, s.level.name, s.badges

Where the profile is stored (browser now, shared database later) is not this module's business.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache

from sitt.paths import DATA_DIR
from sitt.units import Unit, load_units, tasks_in, task_order, unit_of

# --------------------------------------------------------------------------- #
# Rules (from the design; values marked "proposal" are not in the design)
# --------------------------------------------------------------------------- #

XP_BY_HINTS = {0: 50, 1: 30, 2: 20, 3: 10}   # 2 and 3 hints: proposal
XP_DAILY = 20                                # first solved task of a day
XP_UNIT_MASTERED = 200
XP_CHECK = 10                                # a check-yourself question answered right (first time)
MASTERY_TASKS = 5                            # a unit is mastered after this many tasks without a hint
FREEZES_PER_MONTH = 1                        # missed days per month that don't break the streak

BADGES_FILE = DATA_DIR / "badges.json"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Event:
    kind: str                  # "solved" (a task, first time), "check" (a check-yourself question answered
                               # right) or "practice" (a task solved again: counts for the streak, no XP)
    item: str                  # task id ("P3") or question id ("U4-1")
    day: str                   # "2026-12-03"
    hints: int = 0             # hints used before solving
    solution_seen: bool = False


@dataclass(frozen=True)
class Profile:
    id: str                    # random id created in the browser
    nickname: str = ""
    events: tuple[Event, ...] = ()


@dataclass(frozen=True)
class UnitProgress:
    unit: Unit
    total: int                 # tasks in the unit
    solved: int
    no_hint: int               # solved without a hint
    needed: int                # tasks without a hint needed for mastery
    mastered: bool

    @property
    def status(self) -> str:
        if not self.total:
            return "No tasks yet"
        return "Mastered" if self.mastered else ("In progress" if self.solved else "Not started")


@dataclass(frozen=True)
class BadgeState:
    id: str
    name: str
    icon: str
    text: str                  # what it is for
    earned: bool
    progress: str              # what's missing, e.g. "3 more Joins tasks without a hint"


@dataclass(frozen=True)
class Summary:
    xp_total: int
    xp_week: int
    streak: int
    freezes_left: int
    week: list[tuple[str, bool, bool]]     # (weekday, practised, is today) for Mon..Sun of this week
    tasks_solved: int
    tasks_total: int
    units: list[UnitProgress]
    level: Unit                            # first unit (with tasks) that is not mastered yet
    continue_unit: Unit                    # where to go on: the last practised unit, if not mastered
    next_task: object | None               # first unsolved task in continue_unit
    badges: list[BadgeState] = field(default_factory=list)
    ledger: list[tuple[str, str, int]] = field(default_factory=list)   # (day, reason, xp), oldest first

    @property
    def units_mastered(self) -> int:
        return sum(1 for u in self.units if u.mastered)

    @property
    def units_with_tasks(self) -> int:
        return sum(1 for u in self.units if u.total)


# --------------------------------------------------------------------------- #
# Recording what happened
# --------------------------------------------------------------------------- #

def solved_ids(profile: Profile) -> set[str]:
    return {e.item for e in profile.events if e.kind == "solved"}


def solve_xp(hints: int, solution_seen: bool = False) -> int:
    """XP for solving a task: fewer hints, more XP; none after looking at the reference solution."""
    return 0 if solution_seen else XP_BY_HINTS.get(max(0, min(hints, 3)), 0)


def record_solve(profile: Profile, task_id: str, hints: int, today: date, tasks: Sequence,
                 solution_seen: bool = False) -> tuple[Profile, list[tuple[str, int]]]:
    """Add a solved task. Returns the new profile and the XP gained by it (empty if solved before).

    A task solved again gives no XP, but it is practice: one "practice" event per task and day keeps
    the streak going (sitt.progress.streak), so a day of only repeating tasks still counts.
    """
    if task_id in solved_ids(profile):
        day = today.isoformat()
        if any(e.item == task_id and e.day == day and e.kind in ("solved", "practice") for e in profile.events):
            return profile, []
        return replace(profile, events=profile.events + (Event("practice", task_id, day),)), []
    before = _ledger(profile.events, tasks)
    event = Event("solved", task_id, today.isoformat(), max(0, min(int(hints), 3)), bool(solution_seen))
    new = replace(profile, events=profile.events + (event,))
    return new, [(reason, xp) for _, reason, xp in _ledger(new.events, tasks)[len(before):]]


def record_check(profile: Profile, question_id: str, today: date) -> tuple[Profile, list[tuple[str, int]]]:
    """A check-yourself question answered right. XP only the first time."""
    if any(e.kind == "check" and e.item == question_id for e in profile.events):
        return profile, []
    event = Event("check", question_id, today.isoformat())
    return replace(profile, events=profile.events + (event,)), [("Check yourself", XP_CHECK)]


# --------------------------------------------------------------------------- #
# Computing XP, mastery, streak, badges
# --------------------------------------------------------------------------- #

def _needed(total: int) -> int:
    return min(MASTERY_TASKS, total)


def _ledger(events: Sequence[Event], tasks: Sequence) -> list[tuple[str, str, int]]:
    """Every XP gain in order: (day, reason, xp). The single source of all XP numbers."""
    by_id = {t.id: t for t in tasks}
    totals = {u.id: len(tasks_in(u.id, tasks)) for u in load_units()}
    solved: dict[int, set[str]] = {}
    no_hint: dict[int, int] = {}
    days, checks, mastered = set(), set(), set()
    seen_tasks: set[str] = set()
    out = []
    for e in events:
        if e.kind == "solved" and e.item in by_id and e.item not in seen_tasks:
            seen_tasks.add(e.item)
            hints = "without a hint" if e.hints == 0 else f"with {e.hints} hint{'s' if e.hints > 1 else ''}"
            out.append((e.day, f"Solved {e.item} {hints}" + (" (solution seen)" if e.solution_seen else ""),
                        solve_xp(e.hints, e.solution_seen)))
            if e.day not in days:
                days.add(e.day)
                out.append((e.day, "Daily practice", XP_DAILY))
            unit = unit_of(by_id[e.item]).id
            solved.setdefault(unit, set()).add(e.item)
            if e.hints == 0 and not e.solution_seen:
                no_hint[unit] = no_hint.get(unit, 0) + 1
            if unit not in mastered and _is_mastered(totals[unit], len(solved[unit]), no_hint.get(unit, 0)):
                mastered.add(unit)
                out.append((e.day, f"Unit {unit} mastered", XP_UNIT_MASTERED))
        elif e.kind == "check" and e.item not in checks:
            checks.add(e.item)
            out.append((e.day, "Check yourself", XP_CHECK))
    return out


def _is_mastered(total: int, solved: int, no_hint: int) -> bool:
    """Mastered: enough tasks without a hint (design), or simply all tasks of the unit solved."""
    return total > 0 and (no_hint >= _needed(total) or solved >= total)


def _days(events: Sequence[Event]) -> set[date]:
    """The days the student solved a task (new or again): the days that count for the streak."""
    return {date.fromisoformat(e.day) for e in events if e.kind in ("solved", "practice")}


def streak(events: Sequence[Event], today: date) -> tuple[int, int]:
    """(days in a row, freeze days left this month).

    A streak is alive if the student practised today or yesterday. One missed day per month is
    bridged by a freeze (it counts as a day of the streak). Practising today is not required yet:
    the streak only breaks after a full day without practice.
    """
    days = _days(events)
    used: dict[tuple[int, int], int] = {}
    start = today if today in days else today - timedelta(days=1)
    count, d = 0, start
    if start in days:
        while True:
            if d in days:
                count += 1
                d -= timedelta(days=1)
                continue
            month = (d.year, d.month)
            if used.get(month, 0) < FREEZES_PER_MONTH and (d - timedelta(days=1)) in days:
                used[month] = used.get(month, 0) + 1
                count += 1
                d -= timedelta(days=1)
                continue
            break
    left = FREEZES_PER_MONTH - used.get((today.year, today.month), 0)
    return count, max(0, left)


def _longest_run(days: set[date]) -> int:
    best = run = 0
    for d in sorted(days):
        run = run + 1 if (d - timedelta(days=1)) in days and run else 1
        best = max(best, run)
    return best


def _no_hint_runs(events: Sequence[Event], valid: set[str]) -> tuple[int, int]:
    """(current, longest) number of solved tasks in a row without a hint."""
    best = run = 0
    seen = set()
    for e in events:
        if e.kind != "solved" or e.item in seen or e.item not in valid:
            continue
        seen.add(e.item)
        run = run + 1 if (e.hints == 0 and not e.solution_seen) else 0
        best = max(best, run)
    return run, best


@lru_cache(maxsize=None)
def load_badges() -> tuple[dict, ...]:
    return tuple(json.loads(BADGES_FILE.read_text(encoding="utf-8"))["badges"])


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _badges(units: list[UnitProgress], events: Sequence[Event], tasks: Sequence, today: date) -> list[BadgeState]:
    out = []
    for up in units:
        if not up.total:
            continue
        left = max(0, up.needed - up.no_hint)
        out.append(BadgeState(
            f"unit_{up.unit.id}", up.unit.badge, "🎖️", f"Master unit {up.unit.id} · {up.unit.name}", up.mastered,
            "" if up.mastered else f"{_plural(left, 'more ' + up.unit.short + ' task')} without a hint "
                                   f"(or solve all {up.total})"))
    valid = {t.id for t in tasks}
    solved = len({e.item for e in events if e.kind == "solved" and e.item in valid})
    current_streak, _ = streak(events, today)
    best_streak = max(current_streak, _longest_run(_days(events)))
    current_run, best_run = _no_hint_runs(events, valid)
    checks = len({e.item for e in events if e.kind == "check"})
    with_tasks = [u for u in units if u.total]
    for b in load_badges():
        n = int(b.get("n", 0))
        kind = b["type"]
        if kind == "solved":
            earned, progress = solved >= n, f"{_plural(max(0, n - solved), 'more task')} to solve"
        elif kind == "streak":
            earned, progress = best_streak >= n, f"{_plural(max(0, n - current_streak), 'more day')} in a row"
        elif kind == "no_hint_row":
            earned, progress = best_run >= n, f"{_plural(max(0, n - current_run), 'more task')} in a row without a hint"
        elif kind == "checks":
            earned, progress = checks >= n, f"{_plural(max(0, n - checks), 'more question')} to answer"
        elif kind == "all_units":
            left = sum(1 for u in with_tasks if not u.mastered)
            earned, progress = bool(with_tasks) and left == 0, f"{_plural(left, 'more unit')} to master"
        else:
            continue
        out.append(BadgeState(b["id"], b["name"], b.get("icon", "🏅"), b["text"], earned, "" if earned else progress))
    return out


def unit_progress(events: Sequence[Event], tasks: Sequence) -> list[UnitProgress]:
    by_id = {t.id: t for t in tasks}
    first = {}
    for e in events:
        if e.kind == "solved" and e.item in by_id and e.item not in first:
            first[e.item] = e
    out = []
    for u in load_units():
        unit_tasks = tasks_in(u.id, tasks)
        done = [first[t.id] for t in unit_tasks if t.id in first]
        no_hint = sum(1 for e in done if e.hints == 0 and not e.solution_seen)
        out.append(UnitProgress(u, len(unit_tasks), len(done), no_hint, _needed(len(unit_tasks)),
                                _is_mastered(len(unit_tasks), len(done), no_hint)))
    return out


def summarize(profile: Profile, tasks: Sequence, today: date) -> Summary:
    """Everything the Home and Game pages show."""
    events = profile.events
    ledger = _ledger(events, tasks)
    monday = today - timedelta(days=today.weekday())
    week_days = [monday + timedelta(days=i) for i in range(7)]
    practised = _days(events)
    units = unit_progress(events, tasks)
    with_tasks = [u for u in units if u.total]
    open_units = [u for u in with_tasks if not u.mastered]
    level = (open_units[0] if open_units else with_tasks[-1]).unit

    by_id = {t.id: t for t in tasks}
    last = next((by_id[e.item] for e in reversed(events) if e.kind == "solved" and e.item in by_id), None)
    progress_of = {u.unit.id: u for u in units}
    continue_unit = level
    if last is not None:
        last_unit = unit_of(last)
        if not progress_of[last_unit.id].mastered or progress_of[last_unit.id].solved < progress_of[last_unit.id].total:
            continue_unit = last_unit
    solved = solved_ids(profile)
    next_task = next((t for t in tasks_in(continue_unit.id, tasks) if t.id not in solved), None)

    count, freezes = streak(events, today)
    return Summary(
        xp_total=sum(xp for _, _, xp in ledger),
        xp_week=sum(xp for day, _, xp in ledger if date.fromisoformat(day) >= monday),
        streak=count, freezes_left=freezes,
        week=[(WEEKDAYS[i], d in practised, d == today) for i, d in enumerate(week_days)],
        tasks_solved=len(solved & set(by_id)), tasks_total=len(tasks),
        units=units, level=level, continue_unit=continue_unit, next_task=next_task,
        badges=_badges(units, events, tasks, today), ledger=ledger,
    )


def task_position(task, tasks: Sequence) -> tuple[Unit, int, int]:
    """(unit, position, count) of a task in its unit: 'Unit 4 · Task 3 of 8'."""
    unit = unit_of(task)
    unit_tasks = tasks_in(unit.id, tasks)
    return unit, [t.id for t in unit_tasks].index(task.id) + 1, len(unit_tasks)


# --------------------------------------------------------------------------- #
# Reading and writing profiles (the data is checked: it comes from the browser)
# --------------------------------------------------------------------------- #

MAX_EVENTS = 5000
_ID_RE = re.compile(r"^[0-9a-f-]{8,40}$")
_ITEM_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ProfileError(ValueError):
    """The stored profile is not valid (it is then ignored)."""


def clean_nickname(text: str) -> str:
    """Letters, digits, spaces and _ . - only, at most 24 characters."""
    return re.sub(r"[^\w .-]", "", str(text or ""), flags=re.UNICODE).strip()[:24]


def profile_to_dict(p: Profile) -> dict:
    return {"v": 1, "id": p.id, "nickname": p.nickname,
            "events": [[e.kind, e.item, e.day, e.hints, int(e.solution_seen)] for e in p.events]}


def profile_from_dict(raw) -> Profile:
    """Turn stored data back into a Profile, or raise ProfileError. Unknown fields are rejected."""
    if not isinstance(raw, dict) or raw.get("v") != 1:
        raise ProfileError("unknown profile format")
    pid = raw.get("id")
    if not isinstance(pid, str) or not _ID_RE.match(pid):
        raise ProfileError("invalid id")
    events_raw = raw.get("events", [])
    if not isinstance(events_raw, list) or len(events_raw) > MAX_EVENTS:
        raise ProfileError("invalid events")
    events = []
    for e in events_raw:
        if not (isinstance(e, list) and len(e) == 5):
            raise ProfileError("invalid event")
        kind, item, day, hints, seen = e
        if kind not in ("solved", "check", "practice") or not (isinstance(item, str) and _ITEM_RE.match(item)):
            raise ProfileError("invalid event")
        if not (isinstance(day, str) and _DAY_RE.match(day)):
            raise ProfileError("invalid day")
        try:
            date.fromisoformat(day)
        except ValueError as err:
            raise ProfileError("invalid day") from err
        if not (isinstance(hints, int) and not isinstance(hints, bool) and 0 <= hints <= 3) or seen not in (0, 1):
            raise ProfileError("invalid event values")
        events.append(Event(kind, item, day, hints, bool(seen)))
    return Profile(pid, clean_nickname(raw.get("nickname", "")), tuple(events))


def merge(a: Profile, b: Profile) -> Profile:
    """Both profiles' events (a first), without duplicates; a's id, the first non-empty nickname."""
    seen, events = set(), []
    for e in a.events + b.events:
        key = (e.kind, e.item, e.day) if e.kind == "practice" else (e.kind, e.item)   # practice: once per day
        if key not in seen:
            seen.add(key)
            events.append(e)
    return Profile(a.id, a.nickname or b.nickname, tuple(sorted(events, key=lambda e: e.day)))


def first_unsolved(tasks: Sequence, profile: Profile):
    """The easiest unsolved task overall (fallback for 'continue')."""
    solved = solved_ids(profile)
    return next((t for t in sorted(tasks, key=task_order) if t.id not in solved), None)
