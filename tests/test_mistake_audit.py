"""Typical student mistakes must keep getting a specific explanation (see scripts/mistake_audit.py).

A vague diagnosis ("one condition is different") makes the LLM guess, and guesses produce wrong
hints, like the job-title hint for `department = Sales`.
"""

import importlib.util
import re
from pathlib import Path

import pytest

from sitt.diagnosis import diagnose
from sitt.tasks import load_tasks

_spec = importlib.util.spec_from_file_location(
    "mistake_audit", Path(__file__).resolve().parents[1] / "scripts" / "mistake_audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)

ALWAYS_SPECIFIC = [
    "wrong upper/lower case", "misspelled column", "comma before FROM", "keyword typo (SELEC)",
    "missing GROUP BY", "HAVING written as WHERE", "IS NULL written as = NULL", "missing DISTINCT",
    "COUNT(DISTINCT x) as COUNT(x)", "LEFT JOIN as JOIN", "NOT EXISTS as EXISTS", ">= written as >",
]


@pytest.mark.parametrize("mistake", ALWAYS_SPECIFIC)
def test_typical_mistake_gets_a_specific_explanation(mistake):
    mutate = audit.MUTATIONS[mistake]
    weak = []
    for task in load_tasks():
        sql = mutate(task.gold_sql)
        if not sql:
            continue
        verdict, _, findings = audit.classify(task, sql)
        if verdict in ("vague", "nothing"):
            weak.append((task.id, findings[0].message[:80] if findings else "no finding"))
    assert weak == []


def test_error_messages_are_never_raw_sqlite_syntax_errors():
    for task in load_tasks():
        for mutate in audit.MUTATIONS.values():
            sql = mutate(task.gold_sql)
            if not sql:
                continue
            _, check, _ = audit.classify(task, sql)
            assert not re.search(r'near "[^"]*": syntax error|incomplete input|unrecognized token', check.message)


def test_reference_solutions_get_no_findings():
    """No false alarms: a correct query compared with itself has nothing to report."""
    noisy = [t.id for t in load_tasks() if diagnose(t.gold_sql, t.gold_sql, t.text)]
    assert noisy == []
