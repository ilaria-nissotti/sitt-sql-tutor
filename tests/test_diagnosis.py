"""Tests for the code-based diagnosis (sitt.diagnosis) and the "improved" strategies.

No real LLM is called.
"""

import csv

import pytest

import run_eval
from sitt.checker import check_query
from sitt.diagnosis import diagnose, describe_findings, split_clauses, split_joins, split_top_level
from sitt.hints import generate_hint
from sitt.llm import TokenUsage, get_model_config
from sitt.strategies import available_strategies, strategy_groups
from sitt.strategies._improved import grounded_hint, problems_with_hint
from sitt.strategies.common import HintContext
from sitt.tasks import get_task, load_tasks


def _findings(task_id, label):
    task = get_task(task_id)
    wrong = next(w for w in task.wrong_answers if w.label == label)
    return diagnose(task.gold_sql, wrong.sql, task.text)


def _context(task_id="E10", label="C"):
    task = get_task(task_id)
    wrong = next(w for w in task.wrong_answers if w.label == label)
    return HintContext(task=task, student_sql=wrong.sql, check=check_query(task, wrong.sql))


class ScriptedClient:
    """Stands in for LLMClient and returns the given replies one after another."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0
        self.name = "fake"
        self.config = get_model_config("offline")
        self.last_usage = TokenUsage(prompt=100, reply=10)

    def complete(self, messages):
        self.calls += 1
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


# --- splitting SQL ------------------------------------------------------------

def test_split_clauses_keeps_subqueries_inside():
    parts = split_clauses("SELECT a FROM t WHERE x IN (SELECT y FROM u WHERE z = 1) GROUP BY a")
    assert [c for c, _ in parts] == ["SELECT", "FROM", "WHERE", "GROUP BY"]


def test_split_top_level_and_ignores_between_and_subqueries():
    conds = split_top_level("a = 1 AND b BETWEEN 2 AND 3 AND c IN (SELECT d FROM e WHERE f AND g)", "AND")
    assert len(conds) == 3


def test_split_joins():
    joins = split_joins("Ranking r JOIN Ceremony g ON g.CerID = r.CerID LEFT JOIN Bank c ON c.BID = r.BID")
    assert [(k, t) for k, t, _ in joins] == [("", "Ranking"), ("JOIN", "Ceremony"), ("LEFT JOIN", "Bank")]


# --- finding the mistake ------------------------------------------------------

@pytest.mark.parametrize("task_id, label, expected", [
    ("E10", "C", "WHERE vs. HAVING"),            # aggregate in WHERE
    ("E16", "A", "integer division"),
    ("E20", "A", "integer division"),
    ("E16", "B", "nested aggregates"),
    ("E18", "A", "LIMIT and ties"),
    ("E10", "A", "COUNT vs. COUNT(DISTINCT"),
    ("E29", "B", "DML statement"),
    ("E3", "A", "one row vs. on several rows"),
    ("E20", "C", "boundaries"),                   # >= instead of >
])
def test_rules_name_the_concept(task_id, label, expected):
    assert expected in describe_findings(_findings(task_id, label))


@pytest.mark.parametrize("task_id, label, clause", [
    ("E2", "B", "JOIN Bank ON"),      # joined on the wrong bank column
    ("E2", "C", "WHERE"),             # missing NoAward filter
    ("E5", "A", "JOIN Ceremony ON"),  # missing sponsoring-bank join condition
    ("E5", "C", "JOIN Manager ON"),
    ("E10", "B", "GROUP BY"),
    ("E29", "A", "WHERE"),            # missing year condition
])
def test_clause_differences_point_at_the_right_clause(task_id, label, clause):
    assert clause in [f.clause for f in _findings(task_id, label)]


def test_reference_can_be_hidden():
    text = describe_findings(_findings("E2", "C"), show_reference=False)
    assert "NoAward" not in text and "r.Award" in text      # names the column, not the condition


def test_every_wrong_answer_gets_a_finding():
    for task in load_tasks():
        for wrong in task.wrong_answers:
            assert diagnose(task.gold_sql, wrong.sql, task.text), (task.id, wrong.label)


# --- checking hints -----------------------------------------------------------

def test_hint_check_rejects_made_up_alias_and_the_fix():
    ctx = _context("E2", "B")
    assert "alias" in problems_with_hint(ctx, "Look at how you use x9.BID in your join.")
    assert "fix" in problems_with_hint(ctx, "You should write c.BID = r.BID instead.")
    assert problems_with_hint(ctx, "Look at `c.BID = g.BID`: which bank does g.BID describe?") == ""


def test_grounded_hint_format():
    reply = "<quote>LIMIT 3</quote>\n<hint>It stops after three rows. What about ties?</hint>"
    assert grounded_hint(reply) == "Look at `LIMIT 3`: It stops after three rows. What about ties?"
    assert grounded_hint("Just a plain hint.") == "Just a plain hint."


# --- improved strategies ------------------------------------------------------

def test_improved_group_exists():
    assert {"diff_guided", "grounded", "few_shot_misconceptions", "no_solution", "two_step",
            "self_check", "combined"} <= set(strategy_groups()["improved"])
    assert "zero_shot" in strategy_groups()["baseline"]


@pytest.mark.parametrize("name", ["diff_guided", "no_solution"])
def test_strategies_without_solution_do_not_send_it(name):
    ctx = _context("E2", "C")
    prompt = str(available_strategies()[name].build_messages(ctx))
    assert ctx.task.gold_sql not in prompt and "Reference solution" not in prompt


def test_few_shot_misconceptions_examples_do_not_use_the_evaluation_database():
    from sitt.strategies import few_shot_misconceptions
    text = str(few_shot_misconceptions.EXAMPLES)
    for table in ("Ranking", "Ceremony", "Manager", "Bank", "Category"):
        assert table not in text


def test_two_step_writer_never_sees_the_solution():
    ctx = _context("E2", "C")
    client = ScriptedClient("PART: WHERE g.CYear = 2024\nCONCEPT: filtering\nMISTAKE: nominations are counted.\n"
                            "```sql\nSELECT secret\n```", "Look at your WHERE clause: what about nominations?")
    result = generate_hint(ctx.task, ctx.student_sql, ctx.check, available_strategies()["two_step"], client)
    assert result.calls == 2 and result.prompt_tokens == 200
    writer_prompt = str(result.messages[result.messages.index(
        next(m for m in result.messages if "LLM call 2" in m["content"])):])
    assert ctx.task.gold_sql not in writer_prompt and "SELECT secret" not in writer_prompt
    assert result.hint.startswith("Look at your WHERE clause")


def test_self_check_retries_until_the_hint_passes():
    ctx = _context("E2", "B")
    client = ScriptedClient("Change it to c.BID = r.BID.", "Look at `c.BID = g.BID`: which bank does g.BID describe?")
    result = generate_hint(ctx.task, ctx.student_sql, ctx.check, available_strategies()["self_check"], client)
    assert result.calls == 2
    assert result.hint.startswith("Look at `c.BID = g.BID`")
    assert "gives the fix away" in result.raw_reply


def test_combined_runs_offline():
    from sitt.llm import LLMClient
    ctx = _context()
    result = generate_hint(ctx.task, ctx.student_sql, ctx.check, available_strategies()["combined"],
                           LLMClient.from_name("offline"))
    assert result.hint and not result.error and result.calls >= 2


# --- runner: --group and --csv ------------------------------------------------

def test_eval_group_with_csv(tmp_path):
    code = run_eval.main(["--group", "improved", "--model", "offline", "--tasks", "E7", "--csv",
                          "--out", str(tmp_path)])
    assert code == 0
    folder = tmp_path / "offline"
    [csv_path] = [p for p in folder.glob("improved_*.csv") if not p.stem.endswith("_summary")]
    with csv_path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    n_strategies = len(strategy_groups()["improved"])
    assert len(rows) == 3 * n_strategies                     # E7 has 3 wrong answers
    assert {"Hint", "Leak Suspected", "Automatic Diagnosis", "LLM Calls", "Strategy"} <= set(rows[0])
    assert not any(h.startswith("Rating") for h in rows[0])
    [summary] = list(folder.glob("improved_*_summary.csv"))
    with summary.open(encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == n_strategies


def test_eval_unknown_group(tmp_path):
    assert run_eval.main(["--group", "nope", "--model", "offline", "--out", str(tmp_path)]) == 2
