"""The course topics (units) and which tasks belong to them.

The units live in data/units.json. Each unit is a group of concepts (data/concepts.json),
so tasks don't need to be tagged by hand: a task belongs to the highest unit among its concepts
(a JOIN + GROUP BY task is in unit 8, because you need unit 8 to solve it).

    from sitt.units import load_units, unit_of, tasks_in
    unit_of(task).name            # 'GROUP BY and HAVING'
    tasks_in(4, tasks)            # the Joins tasks, easiest first
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from sitt.concepts import concept_ids
from sitt.paths import DATA_DIR

UNITS_FILE = DATA_DIR / "units.json"

# Concepts that don't decide a task's unit (almost every query uses them, or they are a side issue).
_NOT_DECIDING = frozenset({"SELECT_BASICS", "INTEGER_DIVISION"})


@dataclass(frozen=True)
class Unit:
    id: int                    # 1, 2, ... in teaching order
    name: str                  # "Joins"
    short: str                 # shorter label for small chips
    badge: str                 # badge for mastering the unit, e.g. "JOIN Master"
    concepts: tuple[str, ...]


@lru_cache(maxsize=None)
def load_units() -> tuple[Unit, ...]:
    """All units in teaching order. Raises ValueError if units.json and concepts.json don't fit together."""
    raw = json.loads(UNITS_FILE.read_text(encoding="utf-8"))
    units = tuple(Unit(id=u["id"], name=u["name"], short=u.get("short", u["name"]), badge=u["badge"],
                       concepts=tuple(u["concepts"])) for u in raw["units"])
    if [u.id for u in units] != list(range(1, len(units) + 1)):
        raise ValueError(f"{UNITS_FILE.name}: unit ids must be 1, 2, 3, ... in order.")
    seen: dict[str, int] = {}
    for u in units:
        for c in u.concepts:
            if c not in concept_ids():
                raise ValueError(f"{UNITS_FILE.name}: unit {u.id} names unknown concept {c!r}.")
            if c in seen:
                raise ValueError(f"{UNITS_FILE.name}: concept {c!r} is in units {seen[c]} and {u.id}.")
            seen[c] = u.id
    missing = sorted(concept_ids() - set(seen))
    if missing:
        raise ValueError(f"{UNITS_FILE.name}: concepts without a unit: {missing}.")
    return units


def get_unit(unit_id: int) -> Unit:
    for u in load_units():
        if u.id == unit_id:
            return u
    raise KeyError(f"Unknown unit {unit_id}.")


@lru_cache(maxsize=None)
def _unit_of_concept() -> dict[str, int]:
    return {c: u.id for u in load_units() for c in u.concepts}


def unit_of(task) -> Unit:
    """The unit a task belongs to: the highest unit among its (deciding) concepts."""
    mapping = _unit_of_concept()
    deciding = [c for c in task.concepts if c not in _NOT_DECIDING] or list(task.concepts)
    ids = [mapping[c] for c in deciding if c in mapping]
    return get_unit(max(ids) if ids else 1)


def _natural(task_id: str) -> tuple:
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", task_id))


def task_order(task) -> tuple:
    """Easiest first; tasks without a difficulty last; then by id (P2 before P10)."""
    return (task.difficulty if task.difficulty is not None else 99, _natural(task.id))


def tasks_in(unit_id: int, tasks: Iterable) -> list:
    """The tasks of a unit, easiest first."""
    return sorted((t for t in tasks if unit_of(t).id == unit_id), key=task_order)


def slide_range(unit: Unit, slide_map) -> tuple[int, int, int] | None:
    """(lecture, first slide, last slide) where the unit's concepts are introduced in the student's
    slides, or None (no slides, or the unit is not in them). Only the lecture with most of them counts."""
    if slide_map is None:
        return None
    places = [slide_map.intro(c) for c in unit.concepts]
    places = [p for p in places if p]
    if not places:
        return None
    lectures = [lec for lec, _ in places]
    lecture = max(set(lectures), key=lambda lec: (lectures.count(lec), -lec))
    slides = sorted(s for lec, s in places if lec == lecture)
    return lecture, slides[0], slides[-1]


def format_range(place: tuple[int, int, int] | None) -> str:
    """(4, 155, 160) -> 'Lecture 4 · slides 155–160'; '' without slides."""
    if not place:
        return ""
    lecture, first, last = place
    return f"Lecture {lecture} · slide {first}" if first == last else f"Lecture {lecture} · slides {first}–{last}"


def units_with_tasks(tasks: Sequence) -> list[Unit]:
    return [u for u in load_units() if tasks_in(u.id, tasks)]
