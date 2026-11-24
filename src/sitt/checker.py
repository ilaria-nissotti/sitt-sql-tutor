"""Deterministic answer checking (no LLM involved).

`check_query(task, student_sql)` runs the student's query and the task's gold
query on fresh copies of the database and compares the results:

* Rows are compared as a multiset (duplicates count, row order is ignored).
* Column names and column order are ignored: `SELECT city, name` is as good
  as `SELECT name, city`.
* Row order only matters when the task defines `order_by` (e.g. "sorted by
  name"). Rows that tie on the sort key may come in any order.
* Floats are rounded to 6 decimal places, so 62500 equals 62500.0.
* For INSERT/UPDATE/DELETE tasks, the contents of every table after the
  statement are compared instead.

The result (`CheckResult`) is shown to the student and also handed to the LLM,
so the hint can address the actual mistake.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sitt.database import QueryError, dump_tables, execute, new_database, run_query

if TYPE_CHECKING:
    from sitt.tasks import Task

MAX_DISPLAY_ROWS = 200     # rows of the student's result kept for display
MAX_DIFF_SAMPLES = 5       # missing/extra rows kept as examples
MAX_PERMUTATION_COLUMNS = 6  # try column reorderings up to this width (6! = 720)


@dataclass
class CheckResult:
    """Outcome of checking one query."""

    status: str
    """One of: correct, error, wrong_result, wrong_order, wrong_kind."""

    message: str
    """Short explanation for the student."""

    columns: list[str] = field(default_factory=list)       # student's column names
    rows: list[tuple] = field(default_factory=list)        # student's rows (first MAX_DISPLAY_ROWS)
    expected_count: int | None = None                      # rows in the correct result
    got_count: int | None = None                           # rows in the student's result
    expected_columns: int | None = None
    got_columns: int | None = None
    missing: list[tuple] = field(default_factory=list)     # sample rows the student should have returned
    extra: list[tuple] = field(default_factory=list)       # sample rows that should not be there
    table_diffs: dict[str, dict] = field(default_factory=dict)  # DML tasks: per-table differences

    @property
    def correct(self) -> bool:
        return self.status == "correct"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

_LEADING_COMMENTS = re.compile(r"^\s*(?:--[^\n]*\n|/\*.*?\*/|\s)*", re.S)


def statement_kind(sql: str) -> str:
    """Classify a statement: 'select' for read queries, else its first keyword ('update', ...).

    `WITH ... SELECT` counts as 'select'; `WITH ... UPDATE` counts as 'update'.
    """
    body = _LEADING_COMMENTS.sub("", sql or "").lstrip("( \n\t")
    match = re.match(r"[A-Za-z]+", body)
    word = match.group(0).lower() if match else ""
    if word == "with":
        # The main statement is the first SELECT/INSERT/UPDATE/DELETE outside parentheses.
        depth = 0
        for m in re.finditer(r"\(|\)|\b(select|insert|update|delete)\b", body, re.I):
            token = m.group(0)
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
            elif depth == 0:
                return token.lower()
        return "select"
    if word in ("select", "values"):
        return "select"
    return word or "empty"


def _normalize_value(value):
    if isinstance(value, float):
        rounded = round(value, 6)
        return int(rounded) if rounded.is_integer() else rounded
    if isinstance(value, bytes):
        return value.hex()
    return value


def normalize_rows(rows) -> list[tuple]:
    """Make rows comparable (see module docstring)."""
    return [tuple(_normalize_value(v) for v in row) for row in rows]


def _multiset_diff(expected: list[tuple], got: list[tuple]) -> tuple[list[tuple], list[tuple]]:
    """(rows missing from got, rows in got that are not expected), counting duplicates."""
    e, g = Counter(expected), Counter(got)
    return list((e - g).elements()), list((g - e).elements())


def _matching_column_order(expected: list[tuple], got: list[tuple]) -> tuple[int, ...] | None:
    """Find an order of the student's columns that makes both results equal.

    Returns the column permutation, or None if no reordering makes them equal.
    """
    if not expected and not got:
        return ()
    if not expected or not got:
        return None
    width = len(expected[0])
    if len(got[0]) != width:
        return None

    target = Counter(expected)
    identity = tuple(range(width))
    if Counter(got) == target:
        return identity
    if width > MAX_PERMUTATION_COLUMNS:
        return None
    for perm in itertools.permutations(range(width)):
        if perm != identity and Counter(tuple(row[i] for i in perm) for row in got) == target:
            return perm
    return None


def _sort_key(value):
    """Order like SQLite: NULL < numbers < text."""
    if value is None:
        return (0, 0)
    if isinstance(value, (int, float)):
        return (1, value)
    return (2, str(value))


def _is_sorted(rows: list[tuple], order_by) -> bool:
    """True if rows are sorted by the given (column index, 'asc'|'desc') keys."""
    for a, b in zip(rows, rows[1:]):
        for index, direction in order_by:
            ka, kb = _sort_key(a[index]), _sort_key(b[index])
            if ka == kb:
                continue                       # tie: look at the next key
            if (ka < kb) != (direction == "asc"):
                return False
            break
    return True


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

def check_query(task: "Task", student_sql: str) -> CheckResult:
    """Check a student's query against `task.gold_sql`. Never raises for bad student SQL."""
    sql = (student_sql or "").strip()
    if not sql:
        return CheckResult("error", "Please write a query first.")

    kind = statement_kind(sql)
    if task.kind == "select" and kind != "select":
        return CheckResult(
            "wrong_kind",
            f"This task asks for a query that reads data (SELECT), but your statement starts "
            f"with {kind.upper()}.",
        )
    if task.kind == "dml":
        return _check_dml(task, sql)
    return _check_select(task, sql)


def _check_select(task: "Task", sql: str) -> CheckResult:
    _, expected_raw = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    expected = normalize_rows(expected_raw)

    try:
        columns, got_raw = run_query(task.db_id, sql, setup_sql=task.setup_sql)
    except QueryError as error:
        return CheckResult("error", f"Error: {error}", expected_count=len(expected))
    got = normalize_rows(got_raw)

    details = dict(
        columns=columns,
        rows=got_raw[:MAX_DISPLAY_ROWS],
        expected_count=len(expected),
        got_count=len(got),
        expected_columns=len(expected[0]) if expected else None,
        got_columns=len(columns),
    )

    order = _matching_column_order(expected, got)
    if order is None:
        missing, extra = _multiset_diff(expected, got)
        if expected and got and len(expected[0]) != len(got[0]):
            message = (f"Your result has {len(got[0])} column(s), but {len(expected[0])} are expected. "
                       f"Check which columns the task asks for.")
        elif len(expected) != len(got):
            message = f"Not quite: expected {len(expected)} row(s), your query returns {len(got)}."
        else:
            message = f"Not quite: the number of rows is right ({len(got)}), but some values differ."
        return CheckResult("wrong_result", message,
                           missing=missing[:MAX_DIFF_SAMPLES], extra=extra[:MAX_DIFF_SAMPLES], **details)

    if task.order_by:
        aligned = [tuple(row[i] for i in order) for row in got]
        if not _is_sorted(aligned, task.order_by):
            return CheckResult("wrong_order",
                               "The rows are right, but not in the order the task asks for.", **details)

    return CheckResult("correct", "Correct! Well done.", **details)


def _check_dml(task: "Task", sql: str) -> CheckResult:
    """Run gold and student statements on separate copies and compare all tables afterwards."""
    gold_conn = new_database(task.db_id, allow_dml=True, setup_sql=task.setup_sql)
    student_conn = new_database(task.db_id, allow_dml=True, setup_sql=task.setup_sql)
    try:
        execute(gold_conn, task.gold_sql)
        expected_tables = dump_tables(gold_conn)
        try:
            execute(student_conn, sql)
        except QueryError as error:
            return CheckResult("error", f"Error: {error}")
        changes = student_conn.total_changes
        got_tables = dump_tables(student_conn)
    finally:
        gold_conn.close()
        student_conn.close()

    diffs = {}
    for name, rows in expected_tables.items():
        missing, extra = _multiset_diff(normalize_rows(rows), normalize_rows(got_tables.get(name, [])))
        if missing or extra:
            diffs[name] = {
                "missing": missing[:MAX_DIFF_SAMPLES], "extra": extra[:MAX_DIFF_SAMPLES],
                "missing_count": len(missing), "extra_count": len(extra),
            }

    if not diffs:
        return CheckResult("correct", f"Correct! Your statement changed the data as required "
                                      f"({changes} row change(s)).")
    summary = "; ".join(f"{name}: {d['missing_count']} expected row(s) missing, "
                        f"{d['extra_count']} unexpected row(s)" for name, d in diffs.items())
    return CheckResult("wrong_result",
                       f"Not quite: after your statement the data differs from the expected state ({summary}).",
                       table_diffs=diffs)
