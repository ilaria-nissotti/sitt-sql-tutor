"""Shared progress (sitt.shared_store) against a fake Supabase: no network, no real database."""

from datetime import date

import pytest
import requests

from sitt import shared_store
from sitt.progress import Event, Profile
from sitt.tasks import load_tasks

TODAY = date(2026, 12, 9)              # a Wednesday: Monday 7 Dec starts the week
TASKS = list(load_tasks())
ID_A, ID_B, ID_C = ("aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002",
                    "cccccccc-0000-4000-8000-000000000003")


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code, self._data, self.text = status, data, str(data)

    def json(self):
        return self._data


@pytest.fixture
def db(monkeypatch):
    """Turn the shared store on and record every request; `db.reply` is what the next request gets."""
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co/")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")

    class DB:
        calls: list = []
        reply = FakeResponse(200, [])

    def fake_request(method, url, params=None, json=None, headers=None, timeout=None):
        DB.calls.append({"method": method, "url": url, "params": params, "json": json, "headers": headers})
        if isinstance(DB.reply, Exception):
            raise DB.reply
        return DB.reply

    monkeypatch.setattr(shared_store.requests, "request", fake_request)
    DB.calls = []
    return DB


def solved(task_id, day="2026-12-08", hints=0):
    return ["solved", task_id, day, hints, 0]


def test_off_without_settings(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    assert not shared_store.enabled()


def test_on_with_settings(db):
    assert shared_store.enabled()


def test_save_sends_the_profile_with_the_secret_key(db):
    profile = Profile(ID_A, "tuple_tina", (Event("solved", "P1", "2026-12-08", 1),))
    db.reply = FakeResponse(201, None)
    assert shared_store.save(profile, on_leaderboard=True)
    call = db.calls[0]
    assert call["method"] == "POST" and call["url"] == "https://example.supabase.co/rest/v1/profiles"
    assert call["headers"]["apikey"] == "sb_secret_test"
    assert "Authorization" not in call["headers"]           # new secret keys go in apikey only
    assert "merge-duplicates" in call["headers"]["Prefer"]  # insert or update
    assert call["json"]["id"] == ID_A and call["json"]["nickname"] == "tuple_tina"
    assert call["json"]["events"] == [["solved", "P1", "2026-12-08", 1, 0]]
    assert call["json"]["on_leaderboard"] is True


def test_no_leaderboard_without_a_nickname(db):
    db.reply = FakeResponse(201, None)
    shared_store.save(Profile(ID_A, ""), on_leaderboard=True)
    assert db.calls[0]["json"]["on_leaderboard"] is False


def test_legacy_service_role_key_also_sent_as_bearer(db, monkeypatch):
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "eyJhbGciOi.test.jwt")
    db.reply = FakeResponse(201, None)
    shared_store.save(Profile(ID_A, "x"), False)
    assert db.calls[0]["headers"]["Authorization"] == "Bearer eyJhbGciOi.test.jwt"


def test_load_returns_the_stored_profile(db):
    db.reply = FakeResponse(200, [{"id": ID_A, "nickname": "tina", "events": [solved("P1")], "on_leaderboard": True}])
    stored = shared_store.load(ID_A)
    assert stored.profile.nickname == "tina" and stored.on_leaderboard
    assert stored.profile.events == (Event("solved", "P1", "2026-12-08", 0, False),)
    assert db.calls[0]["params"]["id"] == f"eq.{ID_A}"


def test_load_unknown_id_or_invalid_row_gives_none(db):
    db.reply = FakeResponse(200, [])
    assert shared_store.load(ID_A) is None
    db.reply = FakeResponse(200, [{"id": ID_A, "nickname": "x", "events": [["hacked", "P1", "2026-12-08", 9, 0]],
                                   "on_leaderboard": True}])
    assert shared_store.load(ID_A) is None


@pytest.mark.parametrize("problem", [FakeResponse(500, {"message": "down"}), FakeResponse(401, {"message": "no"}),
                                     requests.ConnectionError("offline")])
def test_database_problems_never_raise(db, problem):
    db.reply = problem
    assert shared_store.load(ID_A) is None
    assert shared_store.save(Profile(ID_A, "x"), True) is False
    assert shared_store.leaderboard(TASKS, TODAY) is None


def test_leaderboard_ranks_by_xp_this_week(db):
    db.reply = FakeResponse(200, [
        {"id": ID_A, "nickname": "one_task", "events": [solved("P1")]},
        {"id": ID_B, "nickname": "two_tasks", "events": [solved("P1"), solved("P2")]},
        {"id": ID_C, "nickname": "last_week", "events": [solved("P1", day="2026-12-01")]},   # no XP this week
    ])
    board = shared_store.leaderboard(TASKS, TODAY)
    assert [e.nickname for e in board] == ["two_tasks", "one_task"]
    assert [e.rank for e in board] == [1, 2]
    assert board[0].xp_week > board[1].xp_week > 0
    params = db.calls[0]["params"]
    assert params["on_leaderboard"] == "is.true"              # only students who opted in
    assert "events" in params["select"] and "on_leaderboard" not in params["select"]


def test_equal_xp_shares_a_rank(db):
    db.reply = FakeResponse(200, [{"id": ID_A, "nickname": "b_same", "events": [solved("P1")]},
                                  {"id": ID_B, "nickname": "a_same", "events": [solved("P1")]}])
    board = shared_store.leaderboard(TASKS, TODAY)
    assert [(e.rank, e.nickname) for e in board] == [(1, "a_same"), (1, "b_same")]


def test_profile_from_browser_is_merged_with_the_database(db, monkeypatch):
    """When the browser sends its profile, the database copy is loaded and merged, then saved back."""
    from types import SimpleNamespace

    from streamlit.testing.v1 import AppTest

    from sitt import profile_store

    # The browser's store sends this profile (its own id, one task solved here).
    browser = {"v": 1, "id": ID_A, "nickname": "", "events": [solved("P2")]}
    monkeypatch.setattr(profile_store, "_component", lambda: (lambda **kw: SimpleNamespace(profile=browser)))

    def app():
        import streamlit as st

        from sitt import profile_store
        profile_store.sync_profile()
        p = profile_store.get_profile()
        st.write(f"{p.nickname}|{sorted(e.item for e in p.events)}|{profile_store.on_leaderboard()}")

    # The database knows this id: nickname, opt-in and one task solved on another day/device.
    db.reply = FakeResponse(200, [{"id": ID_A, "nickname": "tina", "events": [solved("P1")], "on_leaderboard": True}])
    at = AppTest.from_function(app).run()
    assert not at.exception
    assert at.markdown[0].value == "tina|['P1', 'P2']|True"
    saves = [c for c in db.calls if c["method"] == "POST"]
    assert saves and sorted(e[1] for e in saves[-1]["json"]["events"]) == ["P1", "P2"]
    assert saves[-1]["json"]["on_leaderboard"] is True


def test_a_failed_leaderboard_is_not_cached(db):
    """One failed request must not hide the leaderboard for 30 s: the next call asks again."""
    from sitt.ui import student
    student.refresh_leaderboard()
    db.reply = FakeResponse(500, {"message": "temporarily down"})
    assert student.leaderboard() is None
    db.reply = FakeResponse(200, [{"id": ID_A, "nickname": "tina", "events": [solved("P1", day=date.today().isoformat())]}])
    board = student.leaderboard()
    assert board is not None and board[0].nickname == "tina"
    student.refresh_leaderboard()


def test_save_stores_the_total_xp(db):
    db.reply = FakeResponse(201, None)
    shared_store.save(Profile(ID_A, "tina", (Event("solved", "P1", "2026-12-08"),)), True, today=TODAY)
    assert db.calls[0]["json"]["xp_total"] > 0
    shared_store.save(Profile(ID_B, "new"), False, today=TODAY)
    assert db.calls[1]["json"]["xp_total"] == 0


def test_save_works_without_the_xp_column(db, monkeypatch):
    """Before `xp_total` is added in Supabase, the profile is still saved (without the XP)."""
    replies = iter([FakeResponse(400, {"code": "PGRST204", "message": "Could not find the 'xp_total' column of "
                                                                      "'profiles' in the schema cache"}),
                    FakeResponse(201, None)])

    def fake_request(method, url, params=None, json=None, headers=None, timeout=None):
        db.calls.append({"method": method, "json": json})
        return next(replies)

    monkeypatch.setattr(shared_store.requests, "request", fake_request)
    assert shared_store.save(Profile(ID_A, "tina"), True)
    assert "xp_total" in db.calls[0]["json"] and "xp_total" not in db.calls[1]["json"]


def test_other_save_errors_are_not_retried(db):
    db.reply = FakeResponse(500, {"message": "down"})
    assert shared_store.save(Profile(ID_A, "tina"), True) is False
    assert len(db.calls) == 1
