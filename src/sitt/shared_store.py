"""Progress in a shared database (Supabase), so students see each other on the leaderboard.

Turned on by two settings (in .env locally, in the Secrets on Streamlit Cloud):

    SUPABASE_URL=https://<project>.supabase.co
    SUPABASE_SECRET_KEY=sb_secret_...      (the secret key: it stays on the server, never in the browser)

Without them `enabled()` is False and the app keeps progress only in the browser, as before.

One table, `profiles` (see README, "Shared progress"): id (the browser's random id), nickname,
on_leaderboard (opt-in, default false), events (the same list the browser keeps, see
sitt.progress.profile_to_dict), xp_total (total XP, for reading the table) and updated_at.
Nothing from slides or queries is stored there.

A second table, `hint_votes`, holds the votes of the A/B test of two hint prompts (see sitt.ab_test
and the README, "A/B test of two hint prompts"): one row per vote, with both hints, the student's
query and the optional reason. The view `hint_vote_counts` counts the votes per prompt.

Every call is best effort: a network or database error is logged and the caller gets None / [],
so the app never fails because the database is unreachable.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache

import requests

from sitt.progress import Profile, ProfileError, profile_from_dict, profile_to_dict, summarize
from sitt.tasks import load_tasks

log = logging.getLogger(__name__)

TABLE = "profiles"
VOTES_TABLE = "hint_votes"
TIMEOUT = 15         # seconds per request (a free Supabase project can be slow to answer the first call)
LEADERBOARD_SIZE = 10


def _settings() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    return url, key


def enabled() -> bool:
    """True when both settings are there, so progress is shared."""
    url, key = _settings()
    return bool(url and key)


def _request(method: str, params: dict | None = None, json=None, prefer: str = "", errors: list | None = None,
             table: str = TABLE):
    """One call to a table (default: profiles) through Supabase's Data API. Returns the response, or None
    on any error.

    errors: if given, the text of a refused request (status 400 or more) is added to it."""
    url, key = _settings()
    headers = {"apikey": key, "Content-Type": "application/json"}
    if not key.startswith("sb_"):          # older projects: the service_role key is a JWT
        headers["Authorization"] = f"Bearer {key}"
    if prefer:
        headers["Prefer"] = prefer
    try:
        response = requests.request(method, f"{url}/rest/v1/{table}", params=params, json=json,
                                    headers=headers, timeout=TIMEOUT)
    except requests.RequestException as error:
        log.warning("Shared progress: %s failed: %s", method, error)
        return None
    if response.status_code >= 400:
        log.warning("Shared progress: %s -> %s %s", method, response.status_code, response.text[:200])
        if errors is not None:
            errors.append(response.text)
        return None
    return response


@dataclass(frozen=True)
class Stored:
    profile: Profile
    on_leaderboard: bool


def load(profile_id: str) -> Stored | None:
    """The stored profile with this id, or None (not stored yet, unreadable, or database unreachable)."""
    response = _request("GET", params={"select": "id,nickname,events,on_leaderboard", "id": f"eq.{profile_id}"})
    if response is None:
        return None
    rows = response.json()
    if not rows:
        return None
    row = rows[0]
    try:
        profile = profile_from_dict({"v": 1, "id": row["id"], "nickname": row["nickname"], "events": row["events"]})
    except (ProfileError, KeyError, TypeError):
        log.warning("Shared progress: stored profile %s is not valid, ignored", profile_id)
        return None
    return Stored(profile, bool(row.get("on_leaderboard")))


@lru_cache(maxsize=1)
def _tasks() -> tuple:
    return load_tasks()


def save(profile: Profile, on_leaderboard: bool, today: date | None = None) -> bool:
    """Insert or update the profile. True if it was saved.

    Also stores xp_total, the player's total XP (computed from the events, as the app shows it), so
    it can be read in Supabase's Table Editor. If the table has no xp_total column yet, the profile
    is saved without it.
    """
    data = profile_to_dict(profile)
    row = {"id": profile.id, "nickname": profile.nickname, "events": data["events"],
           "on_leaderboard": bool(on_leaderboard and profile.nickname),   # no nickname, no leaderboard
           "updated_at": datetime.now(timezone.utc).isoformat(),
           "xp_total": summarize(profile, _tasks(), today or date.today()).xp_total}
    prefer = "resolution=merge-duplicates,return=minimal"
    errors: list[str] = []
    if _request("POST", json=row, prefer=prefer, errors=errors) is not None:
        return True
    if any("xp_total" in e for e in errors):          # the column wasn't added (yet): save the rest
        without_xp = {k: v for k, v in row.items() if k != "xp_total"}
        return _request("POST", json=without_xp, prefer=prefer) is not None
    return False


@dataclass(frozen=True)
class Entry:
    rank: int
    nickname: str
    xp_week: int
    profile_id: str


def leaderboard(tasks, today: date) -> list[Entry] | None:
    """Everyone who opted in, by XP this week (most first). None if the database is unreachable.

    XP is computed from each profile's events with the same rules as the student's own numbers
    (sitt.progress.summarize). Students with 0 XP this week are left out.
    """
    response = _request("GET", params={"select": "id,nickname,events", "on_leaderboard": "is.true",
                                       "nickname": "neq."})
    if response is None:
        return None
    scored = []
    for row in response.json():
        try:
            profile = profile_from_dict({"v": 1, "id": row["id"], "nickname": row["nickname"], "events": row["events"]})
        except (ProfileError, KeyError, TypeError):
            continue
        xp = summarize(profile, tasks, today).xp_week
        if xp > 0:
            scored.append((xp, profile.nickname, profile.id))
    scored.sort(key=lambda s: (-s[0], s[1].lower()))
    entries, rank = [], 0
    for i, (xp, nickname, pid) in enumerate(scored):
        if i == 0 or xp < scored[i - 1][0]:
            rank = i + 1                      # equal XP = equal rank
        entries.append(Entry(rank, nickname, xp, pid))
    return entries


def save_vote(row: dict) -> bool:
    """Add one A/B test vote to hint_votes (columns: see sitt.ab_test.vote_row). True if it was saved."""
    if not enabled():
        return False
    return _request("POST", json=row, prefer="return=minimal", table=VOTES_TABLE) is not None
