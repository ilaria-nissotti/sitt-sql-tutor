"""Shared pieces of the student app (Home, Practice, Theory, Game).

The pages only draw; everything they show comes from sitt.progress (computed from the profile's
events) and sitt.units. The profile is kept by sitt.profile_store.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import streamlit as st

from sitt import shared_store
from sitt.llm import model_names
from sitt.paths import DATA_DIR
from sitt.profile_store import get_profile, set_profile
from sitt.progress import Summary, record_check, record_solve, summarize
from sitt.tasks import Task, load_tasks
from sitt.units import tasks_in

import sitt.llm  # noqa: E402,F401  (reads .env, so SITT_MODEL / SITT_STRATEGY can be set there too)


def _use_streamlit_secrets() -> None:
    """On Streamlit Cloud, keys and settings are in the app's Secrets (not in .env). Copy the simple
    top-level ones (e.g. OPENROUTER_API_KEY, SITT_MODEL) into the environment, where the rest of the
    code looks for them. Values already set (e.g. from .env) win. Nothing happens without secrets."""
    try:
        secrets = dict(st.secrets)
    except Exception:          # no secrets.toml locally: fine, .env is used
        return
    for name, value in secrets.items():
        if isinstance(value, (str, int, float)) and not os.environ.get(name):
            os.environ[name] = str(value)


_use_streamlit_secrets()

# Hints in the student app: no model/strategy picker (that is the testing page). For the deployed
# app set SITT_MODEL to a cloud model (ollama only runs on your own laptop).
# SITT_MODEL may list several models, separated by commas, e.g.
#   SITT_MODEL=groq-gpt-oss,groq-gpt-oss-20b,groq-qwen
# The design app (app/main.py) then asks them in this order: when one fails (e.g. its daily limit
# is used up), the next one answers (sitt.llm.FallbackClient). MODEL is the first one.
MODELS = model_names(os.environ.get("SITT_MODEL", "")) or ["ollama-llama"]
MODEL = MODELS[0]
STRATEGY = os.environ.get("SITT_STRATEGY", "self_check_ladder")

PAGES_DIR = Path(__file__).resolve().parents[3] / "scripts" / "sitt_pages"
PRACTICE_PAGE = PAGES_DIR / "practice.py"
THEORY_PAGE = PAGES_DIR / "theory.py"


@st.cache_resource(show_spinner=False)
def hint_cache():
    """One hint cache for everyone on this server (see sitt/hint_cache.py)."""
    from sitt.hint_cache import HintCache
    return HintCache(max_entries=2000)


@st.cache_resource(show_spinner=False)
def hint_limit():
    """At most SITT_HINTS_PER_DAY hints per student and day (see sitt/hint_limits.py)."""
    from sitt.hint_limits import DailyHintLimit, hints_per_day
    return DailyHintLimit(hints_per_day())


def all_tasks() -> list[Task]:
    return list(load_tasks())


def today() -> date:
    """Today in Swiss time: the streak and "this week" follow the students' days, not the server's
    clock (Streamlit Cloud runs on UTC, 1-2 hours behind)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Zurich")).date()
    except Exception:            # no time zone data on this computer: its own date
        return date.today()


def summary() -> Summary:
    return summarize(get_profile(), all_tasks(), today())


class _Unavailable(Exception):
    """The database didn't answer. Raised inside the cached function, so a failure is not cached."""


@st.cache_data(ttl=30, show_spinner=False)
def _leaderboard(day: str):
    entries = shared_store.leaderboard(all_tasks(), date.fromisoformat(day))
    if entries is None:
        raise _Unavailable
    return entries


def leaderboard():
    """The weekly leaderboard (sitt.shared_store.Entry list, refreshed at most every 30 s).

    None when there is no shared database or it can't be reached right now. Only answers are
    cached: after a failure the next page load asks the database again."""
    if not shared_store.enabled():
        return None
    try:
        return _leaderboard(today().isoformat())
    except _Unavailable:
        return None


def refresh_leaderboard() -> None:
    """Show changes at once (e.g. after joining the leaderboard), not after 30 s."""
    _leaderboard.clear()


def slide_map():
    """The student's slide map (set by the slide picker in the sidebar), or None."""
    current = st.session_state.get("_sitt_slide_map")
    return current if current is not None and not current.is_empty else None


def on_solved(task: Task, hints: int, solution_seen: bool) -> list[tuple[str, int]]:
    """Practice calls this once when a task is solved: record it and return the XP gained."""
    profile, gains = record_solve(get_profile(), task.id, hints, today(), all_tasks(), solution_seen)
    set_profile(profile)
    return gains


def on_check_answered(question_id: str) -> list[tuple[str, int]]:
    profile, gains = record_check(get_profile(), question_id, today())
    set_profile(profile)
    return gains


def open_practice(unit_id: int, task_id: str | None = None) -> None:
    """Go to the Practice tab at a unit (and task)."""
    unit_tasks = tasks_in(unit_id, all_tasks())
    if not unit_tasks:
        return
    st.session_state["practice_unit"] = unit_id
    st.session_state["practice_task"] = task_id or unit_tasks[0].id
    st.switch_page(PRACTICE_PAGE)


def open_theory(unit_id: int) -> None:
    st.session_state["theory_unit"] = unit_id
    st.switch_page(THEORY_PAGE)


@lru_cache(maxsize=None)
def check_questions() -> tuple[dict, ...]:
    return tuple(json.loads((DATA_DIR / "checks.json").read_text(encoding="utf-8"))["questions"])
