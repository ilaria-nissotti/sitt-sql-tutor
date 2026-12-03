"""Tests for scripts/judge.py (AI judge + decision rule). A fake judge stands in for the LLM."""

import shutil
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

import judge
import rating
import run_eval
from sitt.llm import TokenUsage


def _stats(model, correct=1.0, no_solution=1.0, score=1.5, consistency=None, seconds=2.0, tokens=1000,
           cost=0.0):
    return {"model": model, "strategy": "s", "judged": 30, "errors": 0, "correct_rate": correct,
            "no_solution_rate": no_solution, "gold": score, "misconception": score, "score": score,
            "consistency": consistency, "consistency_cases": 0, "seconds": seconds, "tokens_hint": tokens,
            "cost": cost}


# --- decision rule -----------------------------------------------------------

def test_positions_share_ties_and_put_missing_last():
    assert judge.positions([0.0, 0.0, 0.0002, 0.002]) == [1, 1, 3, 4]
    assert judge.positions([2.0, None, 1.0]) == [2, 3, 1]


def test_decide_excludes_models_below_90_percent():
    rows = judge.decide([_stats("good"), _stats("leaky", no_solution=0.8), _stats("wrong", correct=0.85)])
    assert [r["model"] for r in rows] == ["good", "leaky", "wrong"]
    assert rows[0]["rank"] == 1 and not rows[0]["excluded"]
    assert rows[1]["rank"] == "excluded" and "No solution 80%" in rows[1]["excluded"]
    assert "Correct 85%" in rows[2]["excluded"]
    assert rows[1]["avg_position"] is None                         # excluded models get no positions


def test_decide_ranks_by_average_position_on_time_tokens_price():
    rows = judge.decide([
        _stats("haiku", seconds=3.0, tokens=800, cost=0.0002),    # time 3, tokens 1, price 3 -> 2.33
        _stats("gpt-oss", seconds=2.0, tokens=1200, cost=0.0),    # time 2, tokens 3, price 1 -> 2.00
        _stats("gpt-oss-20b", seconds=1.0, tokens=1000, cost=0.0, score=0.5),   # 1, 2, 1 -> 1.33
    ])
    assert [r["model"] for r in rows] == ["gpt-oss-20b", "gpt-oss", "haiku"]
    assert [round(r["avg_position"], 2) for r in rows] == [1.33, 2.0, 2.33]
    assert (rows[0]["pos_time"], rows[0]["pos_tokens"], rows[0]["pos_price"]) == (1, 2, 1)


def test_decide_same_position_decided_by_quality():
    rows = judge.decide([_stats("worse", score=1.0), _stats("better", score=1.8)])
    assert [r["model"] for r in rows] == ["better", "worse"]
    assert rows[0]["note"] and rows[1]["note"]


def test_price_compared_with_median():
    rows = judge.decide([_stats("free", cost=0.0), _stats("cheap", cost=0.0001, score=1.0),
                         _stats("pricey", cost=0.002, score=0.5)])
    prices = {r["model"]: r["price_vs_median"] for r in rows}
    assert prices == {"free": "lower", "cheap": "lower", "pricey": "higher"}


# --- parsing the judge's reply -------------------------------------------------

def test_parse_verdict_accepts_json_with_text_around():
    reply = 'Here is my verdict:\n{"correct": "Pass", "no_solution": "fail", "gold_standard": 2, ' \
            '"misconception": 0, "reason": "ok"}'
    verdict = judge.parse_verdict(reply, judge.validate_hint_verdict)
    assert verdict == {"correct": True, "no_solution": False, "gold_standard": 2, "misconception": 0,
                       "reason": "ok"}


@pytest.mark.parametrize("reply", ["no json here", '{"correct": "maybe", "no_solution": "pass", '
                                   '"gold_standard": 1, "misconception": 1}',
                                   '{"correct": "pass", "no_solution": "pass", "gold_standard": 3, '
                                   '"misconception": 1}'])
def test_parse_verdict_rejects_unusable_replies(reply):
    with pytest.raises(ValueError):
        judge.parse_verdict(reply, judge.validate_hint_verdict)


# --- the whole run with a fake judge -------------------------------------------

class FakeJudgeClient:
    """Returns a fixed verdict; the first reply is broken to test the retry."""

    def __init__(self):
        self.config = SimpleNamespace(model="fake-judge", name="fake-judge", price_input=1.0, price_output=2.0)
        self.last_usage = TokenUsage()
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        self.last_usage = TokenUsage(prompt=100, reply=20)
        if self.calls == 1:
            return "sorry, no JSON"
        if "consistency (0, 1 or 2)" in messages[1]["content"]:
            return '{"consistency": 2, "reason": "same hint every time"}'
        return '{"correct": "pass", "no_solution": "pass", "gold_standard": 2, "misconception": 1, "reason": "fine"}'


def _fake_results(tmp_path, monkeypatch):
    """Screening results for two fake models; model-a has two runs (for Consistency)."""
    run_eval.main(["self_check_ladder", "--model", "offline", "--subset", "screening",
                   "--limit", "4", "--out", str(tmp_path)])
    for name in ("model-a", "model-b"):
        shutil.copytree(tmp_path / "offline", tmp_path / name)
    shutil.rmtree(tmp_path / "offline")
    newest = next((tmp_path / "model-a").glob("*.xlsx"))
    shutil.copy(newest, newest.with_name("self_check_ladder_screening_2000-01-01_0000.xlsx"))
    monkeypatch.setattr(rating, "OUTPUT_DIR", tmp_path)


def test_run_judges_ranks_and_caches(tmp_path, monkeypatch):
    _fake_results(tmp_path, monkeypatch)
    fake = FakeJudgeClient()
    monkeypatch.setattr(judge.LLMClient, "from_name", staticmethod(lambda name: fake))

    path = judge.run("screening", None, None, "fake-judge", runs=3, delay=0, out_dir=tmp_path / "judge")
    wb = load_workbook(path)
    assert wb.sheetnames == ["Decision", "Judgements", "Consistency", "Criteria"]

    headers = [h for h, _, _, _ in judge.DECISION_COLUMNS]
    decision = [dict(zip(headers, r)) for r in wb["Decision"].iter_rows(values_only=True)
                if r[1] in ("model-a", "model-b")]
    assert {r["Rank"] for r in decision} == {1, 2}                  # both ranked, none excluded
    by_model = {r["Model"]: r for r in decision}
    assert by_model["model-a"]["Quality score: mean of both (0-2)"] == 1.5   # mean of gold 2 and misc 1
    assert by_model["model-a"]["Runs measured"] == 2               # time and tokens averaged over both runs
    assert by_model["model-a"]["Consistency (0-2)"] == 2            # from the two runs
    assert by_model["model-b"]["Consistency (0-2)"] == "–"          # only one run
    assert by_model["model-a"]["Total tokens per run"] == 0         # offline model: no tokens
    assert by_model["model-a"]["Price per 1M tokens (in / out)"] == "–"   # not in models.toml

    csv_rows = path.with_suffix(".csv").read_text(encoding="utf-8-sig").splitlines()
    assert csv_rows[0].startswith("Strategy,Rank,Model,\"Average position (time, tokens, price)\"")
    assert len(csv_rows) == 3                                       # header + 2 models

    judgements = list(wb["Judgements"].iter_rows(min_row=2, values_only=True))
    assert judgements and all(r[6] == "Pass" for r in judgements)

    calls = fake.calls
    judge.run("screening", None, None, "fake-judge", runs=3, delay=0, out_dir=tmp_path / "judge")
    assert fake.calls == calls                                      # second run: everything from the cache
