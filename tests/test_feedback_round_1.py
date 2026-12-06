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
