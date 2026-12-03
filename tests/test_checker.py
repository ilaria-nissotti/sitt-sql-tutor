"""Tests for the databases, task loading and the answer checker (no LLM needed).

Run with:  pytest
"""

import pytest

from sitt.checker import check_query, statement_kind
from sitt.database import run_query
from sitt.tasks import get_task, load_tasks

ALL_TASKS = load_tasks()
SELECT_TASKS = [t for t in ALL_TASKS if t.kind == "select"]
WRONG_CASES = [(t, w) for t in ALL_TASKS for w in t.wrong_answers]


def test_all_tasks_load():
    ids = [t.id for t in ALL_TASKS]
    assert ids[:15] == [f"P{i}" for i in range(1, 16)]
    assert ids[15:45] == [f"E{i}" for i in range(1, 31)]
    assert ids[45:] == [f"B{i}" for i in range(1, 8)]
    assert len(WRONG_CASES) == 90


@pytest.mark.parametrize("task", ALL_TASKS, ids=lambda t: t.id)
def test_gold_solution_is_correct(task):
    assert check_query(task, task.gold_sql).correct


@pytest.mark.parametrize("task", SELECT_TASKS, ids=lambda t: t.id)
def test_gold_row_count_matches_workbook(task):
    _, rows = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    assert len(rows) == task.expected_row_count


@pytest.mark.parametrize("task,wrong", WRONG_CASES, ids=lambda x: getattr(x, "id", getattr(x, "label", "")))
def test_wrong_answers_are_rejected(task, wrong):
    assert not check_query(task, wrong.sql).correct


@pytest.mark.parametrize("task_id,label,fragment", [
    ("E10", "C", "Conditions on aggregates go into HAVING"),
    ("E16", "B", "Conditions on aggregates go into HAVING"),
    ("E29", "C", "NOT NULL constraint failed"),
    ("E30", "A", "UNIQUE constraint failed"),
])
def test_expected_errors(task_id, label, fragment):
    task = get_task(task_id)
    wrong = next(w for w in task.wrong_answers if w.label == label)
    result = check_query(task, wrong.sql)
    assert result.status == "error" and fragment in result.message


def test_recursive_query_is_allowed():
    assert check_query(get_task("P15"), get_task("P15").gold_sql).correct


def test_column_order_does_not_matter():
    task = get_task("P1")
    result = check_query(task, "SELECT city, company_name FROM customers WHERE country = 'CH' "
                               "ORDER BY company_name")
    assert result.correct


def test_wrong_order_is_reported_when_task_asks_for_sorting():
    task = get_task("P1")
    result = check_query(task, "SELECT company_name, city FROM customers WHERE country = 'CH' "
                               "ORDER BY company_name DESC")
    assert result.status == "wrong_order"


def test_order_is_ignored_when_task_does_not_ask_for_it():
    task = get_task("P2")
    assert check_query(task, "SELECT DISTINCT category FROM products ORDER BY category DESC").correct


def test_ties_may_come_in_any_order():
    # E2 is sorted by gold, silver, bronze; BNP Paribas and UBS tie (0, 0, 1).
    task = get_task("E2")
    swapped = task.gold_sql.replace("bronze DESC", "bronze DESC, c.BName DESC")
    assert check_query(task, swapped).correct


def test_missing_and_extra_rows_are_reported():
    task = get_task("P5")
    result = check_query(task, "SELECT c.company_name, COUNT(*) FROM customers c "
                               "JOIN orders o ON c.customer_id = o.customer_id GROUP BY c.company_name")
    assert result.status == "wrong_result"
    assert result.expected_count == 7 and result.got_count == 6
    assert result.missing == [("Bergbau Holding", 0)]


def test_too_many_columns():
    result = check_query(get_task("P2"), "SELECT DISTINCT category, product_name FROM products")
    assert result.status == "wrong_result" and "column" in result.message


def test_write_statement_on_select_task_is_refused():
    task = get_task("P1")
    assert check_query(task, "DELETE FROM customers").status == "wrong_kind"
    assert check_query(task, "DROP TABLE customers").status == "wrong_kind"
    # The data is unchanged afterwards.
    assert check_query(task, task.gold_sql).correct


def test_sneaky_write_inside_select_is_denied():
    # Two statements in one submission are rejected.
    result = check_query(get_task("P1"), "SELECT 1; DELETE FROM customers")
    assert result.status == "error"


def test_empty_query():
    assert check_query(get_task("P1"), "   ").status == "error"


@pytest.mark.parametrize("sql,kind", [
    ("SELECT 1", "select"),
    ("  -- comment\nselect 1", "select"),
    ("WITH x AS (SELECT 1) SELECT * FROM x", "select"),
    ("WITH x AS (SELECT 1) UPDATE t SET a = 1", "update"),
    ("UPDATE t SET a = 1", "update"),
    ("INSERT INTO t SELECT 1", "insert"),
])
def test_statement_kind(sql, kind):
    assert statement_kind(sql) == kind
