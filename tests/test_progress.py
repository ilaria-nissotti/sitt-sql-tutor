"""Units, XP, streak, mastery, badges and stored profiles."""

from datetime import date, timedelta

import pytest

from sitt.progress import (Event, Profile, ProfileError, XP_CHECK, XP_DAILY, XP_UNIT_MASTERED, merge,
                           profile_from_dict, profile_to_dict, record_check, record_solve, streak, summarize,
                           task_position)
from sitt.tasks import get_task, load_tasks
from sitt.units import format_range, load_units, slide_range, tasks_in, unit_of

TASKS = load_tasks()
TODAY = date(2026, 12, 3)        # a Thursday
NEW = Profile("0123abcd-0000-4000-8000-000000000000")


def solve(profile, task_id, hints=0, day=TODAY, seen=False):
    return record_solve(profile, task_id, hints, day, TASKS, solution_seen=seen)


# --------------------------------------------------------------------------- units

def test_every_concept_has_exactly_one_unit():
    assert len(load_units()) == 12             # load_units() raises if a concept is missing or doubled


def test_task_belongs_to_the_highest_unit_it_needs():
    assert unit_of(get_task("B1")).id == 1     # SELECT only
    assert unit_of(get_task("B4")).id == 2     # WHERE
    assert unit_of(get_task("P3")).id == 3     # NULL (and WHERE, LIKE)
    assert unit_of(get_task("P15")).id == 10   # recursive


def test_tasks_in_a_unit_are_easiest_first():
    unit2 = tasks_in(2, TASKS)
    assert [t.difficulty for t in unit2] == sorted(t.difficulty for t in unit2)
    unit, pos, count = task_position(unit2[1], TASKS)
    assert (unit.id, pos, count) == (2, 2, len(unit2))


def test_slide_range_from_the_students_slides():
    from sitt.slides import validate
    m = validate({"v": 1, "lectures": [20, 30], "hits": [
        [2, 5, "WHERE_FILTER", 5, 1], [2, 9, "LIKE_PATTERN", 4, 1], [2, 12, "IN_BETWEEN", 4, 1]]})
    unit2 = load_units()[1]
    assert slide_range(unit2, m) == (2, 5, 12)
    assert format_range(slide_range(unit2, m)) == "Lecture 2 · slides 5–12"
    assert slide_range(unit2, None) is None


# --------------------------------------------------------------------------- XP

def test_xp_for_a_solved_task_depends_on_hints():
    p, gains = solve(NEW, "B1", hints=0)
    assert gains == [("Solved B1 without a hint", 50), ("Daily practice", XP_DAILY)]
    p, gains = solve(p, "B2", hints=1)
    assert gains == [("Solved B2 with 1 hint", 30)]        # daily XP only once per day
    p, gains = solve(p, "B3", hints=3, seen=True)
    assert gains[0][1] == 0                                # reference solution seen: no XP for the task


def test_a_task_gives_xp_only_once():
    p, _ = solve(NEW, "B1")
    p2, gains = solve(p, "B1")
    assert gains == [] and p2 == p


def test_mastering_a_unit_gives_a_bonus():
    p = NEW
    for tid in ["B1", "B2"]:
        p, _ = solve(p, tid)
    p, gains = solve(p, "B3")                              # unit 1 has 3 tasks: all solved
    assert ("Unit 1 mastered", XP_UNIT_MASTERED) in gains
    s = summarize(p, TASKS, TODAY)
    assert s.units[0].mastered and s.units[0].status == "Mastered"
    assert s.level.id == 2                                 # next unit to master


def test_check_yourself_gives_xp_once():
    p, gains = record_check(NEW, "U2-1", TODAY)
    assert gains == [("Check yourself", XP_CHECK)]
    assert record_check(p, "U2-1", TODAY)[1] == []


def test_week_xp_and_total():
    p, _ = solve(NEW, "B1", day=TODAY - timedelta(days=10))   # an earlier week
    p, _ = solve(p, "B2", day=TODAY)
    s = summarize(p, TASKS, TODAY)
    assert s.xp_total == 2 * (50 + XP_DAILY)
    assert s.xp_week == 50 + XP_DAILY


# --------------------------------------------------------------------------- streak

def events_on(*days_ago):
    return [Event("solved", f"B{i + 1}", (TODAY - timedelta(days=d)).isoformat()) for i, d in enumerate(days_ago)]


def test_streak_counts_days_in_a_row():
    assert streak(events_on(0, 1, 2), TODAY)[0] == 3
    assert streak(events_on(1, 2), TODAY)[0] == 2         # not practised today yet: still alive
    assert streak(events_on(2, 3), TODAY)[0] == 0         # a whole day missed (and no day before to bridge to)


def test_one_freeze_day_per_month():
    count, left = streak(events_on(0, 2, 3), TODAY)       # day 1 missed: bridged by the freeze
    assert (count, left) == (4, 0)
    mid = date(2026, 12, 20)
    days = [Event("solved", f"B{i}", (mid - timedelta(days=d)).isoformat()) for i, d in enumerate((0, 2, 4))]
    assert streak(days, mid)[0] == 3                       # a second gap in the same month breaks it
    across = [Event("solved", f"B{i}", (TODAY - timedelta(days=d)).isoformat()) for i, d in enumerate((0, 2, 4))]
    assert streak(across, TODAY)[0] == 5                   # Dec 2 and Nov 30: one freeze in each month


def test_week_dots():
    p, _ = solve(NEW, "B1", day=TODAY - timedelta(days=1))   # Wednesday
    week = summarize(p, TASKS, TODAY).week
    assert [d for d, _, _ in week] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert week[2][1] is True and week[3][2] is True         # practised Wednesday; today is Thursday


# --------------------------------------------------------------------------- badges and continue

def test_badges_show_whats_missing():
    p, _ = solve(NEW, "B1")
    badges = {b.id: b for b in summarize(p, TASKS, TODAY).badges}
    assert badges["first_query"].earned
    assert not badges["ten_down"].earned and badges["ten_down"].progress == "9 more tasks to solve"
    assert badges["unit_1"].progress.startswith("2 more SELECT and FROM tasks without a hint")


def test_continue_where_you_stopped():
    p, _ = solve(NEW, "B4")                                 # started unit 2
    s = summarize(p, TASKS, TODAY)
    assert s.continue_unit.id == 2 and s.next_task.id != "B4" and unit_of(s.next_task).id == 2
    first = summarize(NEW, TASKS, TODAY)
    assert first.continue_unit.id == 1 and first.next_task.id == "B1"


# --------------------------------------------------------------------------- stored profiles

def test_profile_round_trip_and_merge():
    p, _ = solve(NEW, "B1", hints=2)
    p = Profile(p.id, "tuple_tina", p.events)
    again = profile_from_dict(profile_to_dict(p))
    assert again == p
    other, _ = solve(Profile(NEW.id), "B2")
    merged = merge(again, other)
    assert {e.item for e in merged.events} == {"B1", "B2"} and merged.nickname == "tuple_tina"


@pytest.mark.parametrize("raw", [
    None, {"v": 2}, {"v": 1, "id": "not an id!"},
    {"v": 1, "id": "0123abcd", "events": [["solved", "B1", "2026-12-03", 9, 0]]},          # 9 hints
    {"v": 1, "id": "0123abcd", "events": [["solved", "<script>", "2026-12-03", 0, 0]]},    # odd item
    {"v": 1, "id": "0123abcd", "events": [["solved", "B1", "2026-13-45", 0, 0]]},          # no such day
    {"v": 1, "id": "0123abcd", "events": [["deleted", "B1", "2026-12-03", 0, 0]]},
])
def test_bad_stored_profiles_are_rejected(raw):
    with pytest.raises(ProfileError):
        profile_from_dict(raw)


def test_nickname_is_cleaned():
    p = profile_from_dict({"v": 1, "id": "0123abcd", "nickname": "<b>tina</b> & co" + "x" * 40, "events": []})
    assert "<" not in p.nickname and len(p.nickname) <= 24
