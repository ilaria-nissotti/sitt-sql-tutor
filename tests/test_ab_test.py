"""A/B test of two hint prompts (sitt.ab_test): both hints, the vote, and where the vote is stored."""

import json
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from sitt import ab_test, llm, shared_store
from sitt.checker import check_query
from sitt.llm import TokenUsage
from sitt.strategies import available_strategies, get_strategy
from sitt.strategies.common import HintContext
from sitt.strategies.s5_few_shot import PROMPT
from sitt.tasks import get_task

ROOT = Path(__file__).resolve().parents[1]
WRONG = "SELECT * FROM nothing_here"


class FakeClient:
    """Stands in for LLMClient: each prompt gets its own recognisable hint; every prompt is kept."""
    prompts: list = []

    def __init__(self, config, max_retries=3):
        self.config, self.max_retries, self.last_usage = config, max_retries, TokenUsage()

    @property
    def name(self):
        return self.config.name

    def complete(self, messages):
        FakeClient.prompts.append(messages)
        if messages[0]["content"] == PROMPT:
            return "Look at the table you read from: does it exist in this database?"
        return "Your FROM part names a table that is not in this database."


@pytest.fixture
def fake_models(monkeypatch, tmp_path):
    FakeClient.prompts = []
    monkeypatch.setattr(llm, "LLMClient", FakeClient)
    monkeypatch.setattr(ab_test, "LOCAL_FILE", tmp_path / "hint_votes.jsonl")
    monkeypatch.setenv("SITT_MODEL", "groq-gpt-oss")
    yield FakeClient
    st.cache_resource.clear()            # the app's cached clients are fakes now


def test_the_two_prompts_exist():
    assert all(name in available_strategies() for name in ab_test.STRATEGIES)


def test_s5_is_the_prompt_that_was_scored():
    task = get_task("B1")
    messages = get_strategy("s5_few_shot").build_messages(HintContext(task, WRONG, check_query(task, WRONG)))
    assert messages[0] == {"role": "system", "content": PROMPT}           # no prewritten rules in front
    assert "Examples of good first hints" in PROMPT
    assert task.gold_sql in messages[1]["content"]                         # with the reference solution, as tested


def test_on_by_default_and_can_be_turned_off(monkeypatch):
    monkeypatch.delenv("SITT_AB_TEST", raising=False)
    assert ab_test.enabled()
    for off in ("off", "0", "false", "No"):
        monkeypatch.setenv("SITT_AB_TEST", off)
        assert not ab_test.enabled()


def test_each_prompt_continues_its_own_hints(fake_models):
    task = get_task("B1")
    earlier = [{"text": "picked hint", "problems": [], "mistakes": [],
                "ab": {"order": list(ab_test.STRATEGIES), "choice": "A",
                       "hints": {"self_check_ladder": {"text": "ladder's first hint"},
                                 "s5_few_shot": {"text": "s5's first hint"}}}}]
    strategies = {n: get_strategy(n) for n in ab_test.STRATEGIES}
    clients = {n: llm.FallbackClient(["groq-gpt-oss"]) for n in ab_test.STRATEGIES}
    results = ab_test.generate_pair(task, WRONG, check_query(task, WRONG), strategies, clients, earlier)
    assert set(results) == set(ab_test.STRATEGIES) and all(ab_test.usable(r) for r in results.values())
    s5_prompt = next(p for p in fake_models.prompts if p[0]["content"] == PROMPT)
    assert "s5's first hint" in s5_prompt[1]["content"] and "ladder's first hint" not in s5_prompt[1]["content"]
    assert ab_test.own_history(earlier, "self_check_ladder")[0] == ("ladder's first hint",)


def test_the_random_order_uses_both_prompts():
    orders = {tuple(ab_test.shuffled(ab_test.STRATEGIES)) for _ in range(50)}
    assert orders == {ab_test.STRATEGIES, ab_test.STRATEGIES[::-1]}


AB = {"order": ["s5_few_shot", "self_check_ladder"], "choice": None,
      "hints": {"s5_few_shot": {"text": "hint s5", "model": "groq-qwen"},
                "self_check_ladder": {"text": "hint ladder", "model": "groq-gpt-oss"}}}


def test_a_vote_names_the_prompt_behind_the_option():
    row = ab_test.vote_row(profile_id="p1", nickname="tina", task_id="B1", hint_number=2, student_sql=WRONG,
                           ab=AB, chosen="B", reason="  clearer ")
    assert row["chosen_strategy"] == "self_check_ladder" and row["chosen_option"] == "B"
    assert row["option_a_strategy"] == "s5_few_shot" and row["option_a_hint"] == "hint s5"
    assert row["option_b_model"] == "groq-gpt-oss" and row["reason"] == "clearer" and row["hint_number"] == 2


def test_a_vote_goes_to_the_hint_votes_table(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    calls = []

    class Created:
        status_code, text = 201, ""

    monkeypatch.setattr(shared_store.requests, "request",
                        lambda method, url, **kw: calls.append((method, url, kw["json"])) or Created())
    row = ab_test.vote_row(profile_id="p1", nickname="", task_id="B1", hint_number=1, student_sql=WRONG,
                           ab=AB, chosen="A", reason="")
    assert ab_test.save_vote(row) == "database"
    assert calls == [("POST", "https://example.supabase.co/rest/v1/hint_votes", row)]


def test_without_the_database_a_vote_goes_to_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(ab_test, "LOCAL_FILE", tmp_path / "votes.jsonl")
    row = ab_test.vote_row(profile_id="p1", nickname="", task_id="B1", hint_number=1, student_sql=WRONG,
                           ab=AB, chosen="A", reason="")
    assert ab_test.save_vote(row) == "file"
    saved = json.loads((tmp_path / "votes.jsonl").read_text(encoding="utf-8"))
    assert saved["chosen_strategy"] == "s5_few_shot" and "created_at" in saved


def test_student_app_shows_both_hints_and_saves_the_vote(fake_models, monkeypatch):
    monkeypatch.setenv("SITT_TESTING", "off")
    monkeypatch.setenv("SITT_AB_TEST", "on")
    at = AppTest.from_file(str(ROOT / "app" / "main.py"), default_timeout=120).run()
    at.switch_page("views/practice.py").run()
    tid = at.session_state["practice_task"]
    at.session_state["tasks"] = {tid: {"sql": WRONG, "run": None, "check": None, "checked_sql": "", "hints": []}}
    at.run()
    next(b for b in at.button if b.label == "Check answer").click().run()
    next(b for b in at.button if b.label == "Get a hint").click().run()
    assert not at.exception
    hint = at.session_state["tasks"][tid]["hints"][0]
    assert sorted(hint["ab"]["order"]) == sorted(ab_test.STRATEGIES) and hint["ab"]["choice"] is None
    assert next(b for b in at.button if b.label == "Next hint").disabled        # vote first

    at.text_area[0].input("It points at my FROM clause")
    next(b for b in at.button if b.label == "Option B helps more").click().run()
    assert not at.exception
    hint = at.session_state["tasks"][tid]["hints"][0]
    picked = hint["ab"]["order"][1]
    assert hint["ab"]["choice"] == "B" and hint["text"] == hint["ab"]["hints"][picked]["text"]
    assert not next(b for b in at.button if b.label == "Next hint").disabled
    vote = json.loads(ab_test.LOCAL_FILE.read_text(encoding="utf-8"))
    assert vote["chosen_strategy"] == picked and vote["reason"] == "It points at my FROM clause"
    assert vote["task_id"] == tid and vote["student_sql"] == WRONG
