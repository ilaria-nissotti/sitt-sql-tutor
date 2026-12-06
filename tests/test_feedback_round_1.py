"""Changes from the first feedback round: model fallback, the columns sentence, more check questions."""

import json
from collections import Counter

import pytest

from sitt import llm
from sitt.llm import FallbackClient, LLMError, TokenUsage, model_names
from sitt.paths import DATA_DIR
from sitt.tasks import get_task
from sitt.ui.practice import columns_note
from sitt.units import load_units


class FakeClient:
    """Stands in for LLMClient: answers, or fails like a used-up daily limit."""

    def __init__(self, config, max_retries=3):
        self.config, self.max_retries = config, max_retries
        self.last_usage = TokenUsage()

    @property
    def name(self):
        return self.config.name

    def complete(self, messages):
        if self.name in FakeClient.failing:
            raise LLMError(f"{self.name}: daily limit reached")
        FakeClient.asked.append(self.name)
        self.last_usage = TokenUsage(prompt=10, reply=5)
        return f"hint from {self.name}"


@pytest.fixture
def fake_models(monkeypatch):
    FakeClient.failing, FakeClient.asked = set(), []
    monkeypatch.setattr(llm, "LLMClient", FakeClient)
    return FakeClient


MODELS = ["groq-gpt-oss", "groq-gpt-oss-20b", "groq-qwen"]


def test_model_names_reads_one_or_several():
    assert model_names("groq-gpt-oss") == ["groq-gpt-oss"]
    assert model_names(" groq-gpt-oss, groq-gpt-oss-20b ,groq-qwen ") == MODELS
    assert model_names("") == []


def test_fallback_uses_the_first_model_when_it_works(fake_models):
    client = FallbackClient(MODELS)
    assert client.complete([]) == "hint from groq-gpt-oss"
    assert client.name == "groq-gpt-oss" and client.last_usage.reply == 5


def test_fallback_moves_on_in_order(fake_models):
    fake_models.failing = {"groq-gpt-oss"}
    client = FallbackClient(MODELS)
    assert client.complete([]) == "hint from groq-gpt-oss-20b"
    assert client.name == "groq-gpt-oss-20b"
    fake_models.failing = {"groq-gpt-oss", "groq-gpt-oss-20b"}
    assert client.complete([]) == "hint from groq-qwen"


def test_fallback_fails_only_when_every_model_failed(fake_models):
    fake_models.failing = set(MODELS)
    with pytest.raises(LLMError) as error:
        FallbackClient(MODELS).complete([])
    assert all(m in str(error.value) for m in MODELS)


def test_only_the_last_model_waits_and_retries(fake_models):
    client = FallbackClient(MODELS)
    for name in MODELS:
        client._client(name)
    assert [client._clients[m].max_retries for m in MODELS] == [1, 1, 3]


def test_columns_note_names_the_columns_when_the_text_does_not():
    # The example from the feedback: the text doesn't say which columns to show.
    assert columns_note(get_task("P3")) == "Show the columns first_name, last_name, job_title and salary_chf."


def test_columns_note_is_empty_when_the_text_names_them():
    assert columns_note(get_task("B6")) == ""      # "...: company name and city."


def test_more_check_questions_for_every_unit():
    questions = json.loads((DATA_DIR / "checks.json").read_text(encoding="utf-8"))["questions"]
    ids = [q["id"] for q in questions]
    assert len(ids) == len(set(ids))
    per_unit = Counter(q["unit"] for q in questions)
    assert all(per_unit[u.id] >= 3 for u in load_units())
    for q in questions:
        assert 0 <= q["answer"] < len(q["options"]) and q["explain"]


# --- Streak: a task solved again counts as practice (no XP) --------------------------------------

from datetime import date as _date  # noqa: E402

from sitt.progress import Profile, merge, profile_from_dict, profile_to_dict, record_solve, streak, summarize  # noqa: E402
from sitt.tasks import load_tasks  # noqa: E402

TASKS = list(load_tasks())
PID = "aaaaaaaa-0000-4000-8000-000000000001"


def test_solving_a_task_starts_a_streak_of_one():
    profile, gains = record_solve(Profile(PID), "B1", 0, _date(2026, 12, 6), TASKS)
    assert gains and streak(profile.events, _date(2026, 12, 6))[0] == 1


def test_solving_an_old_task_again_keeps_the_streak_without_xp():
    profile, _ = record_solve(Profile(PID), "B1", 0, _date(2026, 12, 3), TASKS)
    xp_before = summarize(profile, TASKS, _date(2026, 12, 6)).xp_total
    assert streak(profile.events, _date(2026, 12, 6))[0] == 0          # 3 days ago: streak over
    profile, gains = record_solve(profile, "B1", 0, _date(2026, 12, 6), TASKS)
    assert gains == []                                                  # no XP for the same task again
    assert summarize(profile, TASKS, _date(2026, 12, 6)).xp_total == xp_before
    assert streak(profile.events, _date(2026, 12, 6))[0] == 1          # but today counts
    profile, _ = record_solve(profile, "B1", 0, _date(2026, 12, 7), TASKS)
    assert streak(profile.events, _date(2026, 12, 7))[0] == 2          # tomorrow: 2 days


def test_practice_is_recorded_once_per_task_and_day():
    profile, _ = record_solve(Profile(PID), "B1", 0, _date(2026, 12, 3), TASKS)
    once, _ = record_solve(profile, "B1", 0, _date(2026, 12, 6), TASKS)
    twice, _ = record_solve(once, "B1", 0, _date(2026, 12, 6), TASKS)
    assert len(twice.events) == len(once.events) == 2


def test_practice_events_survive_saving_and_merging():
    profile, _ = record_solve(Profile(PID), "B1", 0, _date(2026, 12, 3), TASKS)
    for day in (6, 7):
        profile, _ = record_solve(profile, "B1", 0, _date(2026, 12, day), TASKS)
    again = profile_from_dict(profile_to_dict(profile))            # browser / database round trip
    assert again == profile
    merged = merge(again, profile)                                  # practice on two days: both kept
    assert sorted(e.day for e in merged.events if e.kind == "practice") == ["2026-12-06", "2026-12-07"]
