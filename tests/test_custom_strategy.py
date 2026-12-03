"""The custom strategy of the testing page: prompt written in the sidebar, case filled in by code."""

import pytest

from sitt.checker import check_query
from sitt.hints import generate_hint
from sitt.llm import LLMClient
from sitt.strategies._custom import CLOSING, RULES, custom_strategy
from sitt.strategies._improved import STRICT_RULES
from sitt.strategies.common import HintContext
from sitt.tasks import load_tasks

TASKS = {t.id: t for t in load_tasks()}
WRONG = "SELECT CYear FROM Ceremony"


def _ctx(previous=()):
    task = TASKS["E5"]
    return HintContext(task=task, student_sql=WRONG, check=check_query(task, WRONG), previous_hints=previous)


def test_your_prompt_is_the_system_message_and_the_case_follows():
    messages = custom_strategy("Only ask questions.", rules="none").build_messages(_ctx(("Look at the join.",)))
    assert messages[0] == {"role": "system", "content": "Only ask questions."}
    user = messages[1]["content"]
    assert TASKS["E5"].text in user and WRONG in user and "Look at the join." in user
    assert TASKS["E5"].gold_sql in user
    assert user.endswith(CLOSING)


def test_schema_has_the_tables_of_solution_and_query_with_keys_and_values():
    user = custom_strategy("x").build_messages(_ctx())[-1]["content"]
    assert "## Database schema" in user
    assert "Ranking(" in user and "Ceremony(" in user          # used by the solution / the query
    assert "Category(" not in user                             # used by neither
    assert "NoAward" in user and "->" in user                  # allowed values, foreign keys


def test_without_solution_and_without_system_prompt():
    messages = custom_strategy("  ", rules="none", include_solution=False).build_messages(_ctx())
    assert [m["role"] for m in messages] == ["user"]
    assert TASKS["E5"].gold_sql not in messages[0]["content"]


def test_unknown_rules_are_refused():
    with pytest.raises(ValueError):
        custom_strategy("x", rules="MY_RULES")


@pytest.mark.parametrize("rules", list(RULES))
def test_prewritten_rules_go_before_your_prompt(rules):
    system = custom_strategy("Only ask questions.", rules=rules).build_messages(_ctx())[0]["content"]
    assert system == (RULES[rules] + "\n\n" if RULES[rules] else "") + "Only ask questions."


def test_only_rules_and_no_own_prompt():
    system = custom_strategy("", rules="STRICT_RULES").build_messages(_ctx())[0]["content"]
    assert system == STRICT_RULES


def test_custom_strategy_generates_a_hint():
    task = TASKS["E5"]
    result = generate_hint(task, WRONG, check_query(task, WRONG), custom_strategy("Ask one question."),
                           LLMClient.from_name("offline"))
    assert result.strategy == "custom" and result.hint and not result.error
