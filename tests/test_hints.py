"""Tests for strategies, leak detection, model config and the evaluation runner.

No real LLM is called: these use the "offline" model or a fake client.
"""

import openpyxl
import pytest

import run_eval
from sitt.checker import check_query
from sitt.hints import detect_leak, extract_sql_fragments, generate_hint
from sitt.llm import LLMClient, TokenUsage, get_model_config, load_model_configs
from sitt.strategies import available_strategies
from sitt.strategies.common import SCHEMA_MODES, HintContext, schema_for_prompt
from sitt.tasks import get_task

STRATEGIES = list(available_strategies().values())


def _context(task_id="E7", label="A"):
    task = get_task(task_id)
    wrong = next(w for w in task.wrong_answers if w.label == label)
    return HintContext(task=task, student_sql=wrong.sql, check=check_query(task, wrong.sql))


class FakeClient:
    """Stands in for LLMClient and returns a fixed reply."""

    def __init__(self, reply):
        self.reply = reply
        self.name = "fake"
        self.config = get_model_config("offline")
        self.last_usage = TokenUsage(prompt=500, reply=60)

    def complete(self, messages):
        return self.reply


# --- schema in prompts ------------------------------------------------------

def test_relevant_schema_only_contains_used_tables():
    ctx = _context("E3", "A")       # uses Manager, Ranking, Ceremony
    text = schema_for_prompt(ctx, "relevant")
    assert "Ranking(" in text and "Ceremony(" in text and "Manager(" in text
    assert "Category(" not in text and "Bank(" not in text


def test_compact_schema_keeps_important_details():
    text = schema_for_prompt(_context(), "compact")
    assert "BID -> Bank.BID [sponsoring bank]" in text        # meaning of a foreign key
    assert "NoAward,Gold,Silver,Bronze" in text                # allowed values
    assert "CerID*" in text                                    # primary key marker


def test_schema_modes_get_smaller():
    ctx = _context()
    sizes = [len(schema_for_prompt(ctx, mode)) for mode in SCHEMA_MODES]
    assert sizes == sorted(sizes, reverse=True) and sizes[-1] == 0


def test_strategy_settings_are_recorded():
    assert available_strategies()["zero_shot"].settings == {"INCLUDE_SOLUTION": True, "SCHEMA": "relevant"}


# --- strategies -------------------------------------------------------------

def test_starter_strategies_exist():
    assert {"zero_shot", "few_shot", "chain_of_thought", "socratic"} <= set(available_strategies())


@pytest.mark.parametrize("strategy", STRATEGIES, ids=lambda s: s.name)
def test_strategy_builds_valid_messages(strategy):
    messages = strategy.build_messages(_context())
    assert messages and all(m["role"] in {"system", "user", "assistant"} and m["content"] for m in messages)
    assert messages[-1]["role"] == "user"
    assert _context().student_sql.strip() in messages[-1]["content"]


def test_few_shot_examples_do_not_use_the_evaluation_database():
    from sitt.strategies import few_shot
    text = str(few_shot.EXAMPLES)
    for table in ("Ranking", "Ceremony", "Manager", "Bank", "Category"):
        assert table not in text


def test_chain_of_thought_shows_only_the_hint():
    from sitt.strategies import chain_of_thought
    reply = "<diagnosis>They forgot the Gold filter.</diagnosis>\n<hint>Check which awards you count.</hint>"
    assert chain_of_thought.extract_hint(reply) == "Check which awards you count."


def test_chain_of_thought_hides_diagnosis_written_as_step_headings():
    from sitt.strategies import chain_of_thought
    reply = ("**Step 1 - Diagnosis**\nThe fix is `r.Award <> 'NoAward'`.\n\n"
             "**Step 2 - Hint**\nThink about which rows you count.")
    assert chain_of_thought.extract_hint(reply) == "Think about which rows you count."


# --- leak detection ---------------------------------------------------------

def test_leak_detected_when_hint_contains_gold_query():
    task = get_task("E7")
    assert detect_leak(task, f"Try this:\n```sql\n{task.gold_sql}\n```")[0]


def test_leak_detected_when_hint_contains_working_alternative():
    task = get_task("P2")
    leak, reason = detect_leak(task, "You could write\nSELECT category FROM products GROUP BY category\n")
    assert leak and "solves" in reason


def test_no_leak_for_vague_hint_or_skeleton():
    task = get_task("E7")
    assert not detect_leak(task, "Think about whether one row can belong to two segments at once.")[0]
    assert not detect_leak(task, "```sql\nSELECT ___ FROM Manager a WHERE ___\n```")[0]


def test_sql_fragments_are_extracted():
    text = "Look:\n```sql\nSELECT 1\n```\nor\nSELECT 2\nFROM t\n\nand `SELECT 3 FROM x` inline."
    assert extract_sql_fragments(text) == ["SELECT 1", "SELECT 2\nFROM t", "SELECT 3 FROM x"]


# --- hint generation --------------------------------------------------------

def test_generate_hint_reports_leak():
    ctx = _context()
    result = generate_hint(ctx.task, ctx.student_sql, ctx.check, available_strategies()["zero_shot"],
                           FakeClient(ctx.task.gold_sql))
    assert result.leak_suspected


def test_generate_hint_with_offline_model():
    ctx = _context()
    result = generate_hint(ctx.task, ctx.student_sql, ctx.check, available_strategies()["few_shot"],
                           LLMClient.from_name("offline"))
    assert "offline" in result.hint and not result.error


# --- model configuration ----------------------------------------------------

def test_models_file_is_valid():
    configs, default = load_model_configs()
    assert default in configs and "offline" in configs


def test_missing_api_key_gives_clear_error(monkeypatch):
    from sitt.llm import LLMError
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        LLMClient.from_name("groq-gpt-oss")


def test_model_that_may_train_is_blocked(monkeypatch):
    from sitt.llm import LLMError
    monkeypatch.delenv("SITT_ALLOW_TRAINING", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    with pytest.raises(LLMError, match="training"):
        LLMClient.from_name("gemini-flash-lite")


def test_blocked_model_allowed_with_override(monkeypatch):
    monkeypatch.setenv("SITT_ALLOW_TRAINING", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    assert LLMClient.from_name("gemini-flash-lite").name == "gemini-flash-lite"


def test_default_model_does_not_train():
    configs, default = load_model_configs()
    assert configs[default].no_training


# --- evaluation runner ------------------------------------------------------

def test_eval_writes_one_excel_per_strategy(tmp_path):
    code = run_eval.main(["zero_shot", "socratic", "--model", "offline", "--tasks", "E7", "--out", str(tmp_path)])
    assert code == 0
    model_dir = tmp_path / "offline"   # one folder per model
    files = sorted(p.name for p in model_dir.glob("*.xlsx"))
    assert len(files) == 2
    assert files[0].startswith("socratic_") and files[1].startswith("zero_shot_")

    sheet = openpyxl.load_workbook(model_dir / files[1])["Hints"]
    header = [c.value for c in sheet[1]]
    assert {"Task ID", "Student Query", "Hint", "Why It Is Wrong (expert)"} <= set(header)
    assert sheet.max_row == 1 + 3   # header + E7's three wrong answers


def test_subsets_refer_to_existing_tasks_with_wrong_answers():
    from sitt.tasks import TASK_SUBSETS
    for name, ids in TASK_SUBSETS.items():
        for task_id in ids:
            assert len(get_task(task_id).wrong_answers) == 3, (name, task_id)


def test_eval_subset_run_is_marked_in_file_name(tmp_path):
    code = run_eval.main(["zero_shot", "--model", "offline", "--subset", "screening", "--out", str(tmp_path)])
    assert code == 0
    [path] = list((tmp_path / "offline").glob("*.xlsx"))
    assert path.name.startswith("zero_shot_screening_")
    sheet = openpyxl.load_workbook(path)["Hints"]
    assert sheet.max_row == 1 + 30     # 10 tasks x 3 wrong answers
