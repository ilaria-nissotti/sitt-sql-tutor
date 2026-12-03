"""Tasks, loaded from the Excel workbooks in data/.

    P1, P2, ...   practice tasks    sheet "Tasks"           SwissData database
    E1, E2, ...   exam-style tasks  sheet "Evaluation Set"  Fund Manager Awards database
                  (each has typical wrong answers + why they are wrong)
    B1, B2, ...   starter tasks     data/basic_tasks.json   SwissData database (units 1 and 2)

Columns are found by their header text (e.g. "Solution", "Wrong Answer A",
"Why A is wrong"), so the team can add tasks or columns in Excel without
changing code. Settings that the Excel files can't express are kept in
TASK_OVERRIDES below.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache

from sitt.checker import statement_kind
from sitt.concepts import detect_in_sql, parse_concept_list
from sitt.database import DATABASES, sheet_rows
from sitt.paths import DATA_DIR

BASIC_TASKS_FILE = DATA_DIR / "basic_tasks.json"


@dataclass(frozen=True)
class WrongAnswer:
    """A typical student mistake from the evaluation set."""

    label: str   # "A", "B", "C"
    sql: str     # the wrong query
    why: str     # expert explanation of the mistake (the gold standard for hints)


@dataclass(frozen=True)
class Task:
    """One SQL exercise."""

    id: str                      # "P5", "E12", ...
    source: str                  # "practice" or "exam"
    db_id: str                   # which database it runs on (see sitt/database.py)
    number: int                  # number in the workbook
    text: str                    # the task as shown to the student
    topic: str                   # SQL topics it covers
    difficulty: int | None       # 1 (very easy) .. 10 (very hard)
    gold_sql: str                # a correct solution
    expected_summary: str        # "Expected Result" column (e.g. "5 row(s): ...")
    kind: str = "select"         # "select" or "dml" (INSERT/UPDATE/DELETE)
    setup_sql: str | None = None  # SQL run before checking (e.g. CREATE TABLE for E30)
    order_by: tuple[tuple[int, str], ...] | None = None  # enforced row order, see TASK_OVERRIDES
    wrong_answers: tuple[WrongAnswer, ...] = field(default_factory=tuple)
    concepts: tuple[str, ...] = field(default_factory=tuple)  # concept ids, see data/concepts.json

    @property
    def expected_row_count(self) -> int | None:
        """Row count stated in the workbook ("5 row(s): ..."), if any."""
        match = re.match(r"\s*(\d+)\s+row", self.expected_summary or "")
        return int(match.group(1)) if match else None


# Row order is only checked where the task text explicitly asks for sorting.
# Format: ((column index in the gold result, "asc" | "desc"), ...).
# Rows that tie on all keys may appear in any order.
TASK_OVERRIDES: dict[str, dict] = {
    "P1": {"order_by": ((0, "asc"),)},                              # "sorted alphabetically by company name"
    "E2": {"order_by": ((1, "desc"), (2, "desc"), (3, "desc"))},    # "sorted by Gold, then Silver, then Bronze"
}


# Named groups of tasks for the evaluation (python scripts/run_eval.py --subset NAME).
# Add your own subsets here.
TASK_SUBSETS: dict[str, tuple[str, ...]] = {
    # 10 exam tasks (30 wrong queries) covering different topics, for comparing models
    # cheaply: CASE, EXISTS/INTERSECT, join conditions, HAVING + NOT EXISTS, an SQL error,
    # NOT EXISTS, two-level aggregation with an error, ties with LIMIT, integer division, UPDATE.
    "screening": ("E2", "E3", "E5", "E6", "E10", "E13", "E16", "E18", "E20", "E29"),
    # 5 of the screening tasks (15 wrong queries), for a faster model comparison: join conditions,
    # an SQL error with GROUP BY/HAVING, NOT EXISTS, ties with LIMIT, integer division (difficulty 4-7).
    "quick": ("E5", "E10", "E13", "E18", "E20"),
}


# --------------------------------------------------------------------------- #
# Reading the task sheets
# --------------------------------------------------------------------------- #

def _records(xlsx, sheet: str) -> list[dict]:
    """Rows of a task sheet as {header: value} dicts. The header row starts with '#'."""
    rows = sheet_rows(xlsx, sheet)
    header_index = next((i for i, row in enumerate(rows) if row and row[0] == "#"), None)
    if header_index is None:
        raise ValueError(f"{xlsx.name}: sheet '{sheet}' has no header row starting with '#'.")

    header = [str(c).strip() if c is not None else "" for c in rows[header_index]]
    records = []
    for row in rows[header_index + 1:]:
        record = {header[i]: row[i] for i in range(min(len(header), len(row))) if header[i]}
        if record.get("#") is not None and record.get("Task"):
            records.append(record)
    return records


def _column(record: dict, *prefixes: str):
    """Value of the first column whose header starts with one of the prefixes."""
    for key, value in record.items():
        if any(key.lower().startswith(p.lower()) for p in prefixes):
            return value
    return None


def _clean_sql(sql) -> str:
    """Strip whitespace and the trailing semicolon."""
    return str(sql or "").strip().rstrip(";").strip()


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _make_task(task_id: str, **fields) -> Task:
    """Create a Task, filling in kind/setup_sql automatically and applying overrides."""
    kind = "select" if statement_kind(fields["gold_sql"]) == "select" else "dml"

    # E30 needs a table that doesn't exist yet; the workbook states it as
    # "Preparation: CREATE TABLE ..." in the expected-result column.
    setup = None
    match = re.search(r"Preparation:\s*(CREATE\s+TABLE[^;]*)", fields["expected_summary"] or "", re.I)
    if match:
        setup = match.group(1).strip()

    # Concepts: the "Concepts" column if the workbook has one for this task, otherwise
    # detected from the gold SQL (see sitt/concepts.py). The column always wins.
    given = fields.pop("concepts_text", None)
    if given and str(given).strip():
        concepts = parse_concept_list(given, where=f"Task {task_id}, column 'Concepts': ")
    else:
        concepts = detect_in_sql(fields["gold_sql"])

    fields = {"kind": kind, "setup_sql": setup, "concepts": concepts, **fields, **TASK_OVERRIDES.get(task_id, {})}
    return Task(id=task_id, **fields)


@lru_cache(maxsize=None)
def load_tasks() -> tuple[Task, ...]:
    """All tasks: practice tasks first, then exam-style tasks."""
    tasks: list[Task] = []

    for rec in _records(DATABASES["swissdata"].xlsx, "Tasks"):
        number = int(rec["#"])
        tasks.append(_make_task(
            f"P{number}",
            source="practice",
            db_id="swissdata",
            number=number,
            text=str(rec["Task"]).strip(),
            topic=str(_column(rec, "Topic") or "").strip(),
            difficulty=_as_int(_column(rec, "Difficulty")),
            gold_sql=_clean_sql(_column(rec, "Solution")),
            expected_summary=str(_column(rec, "Expected Result") or ""),
            concepts_text=_column(rec, "Concepts"),
        ))

    for rec in _records(DATABASES["awards"].xlsx, "Evaluation Set"):
        number = int(rec["#"])
        wrong = tuple(
            WrongAnswer(label, _clean_sql(rec[f"Wrong Answer {label}"]),
                        str(rec.get(f"Why {label} is wrong") or "").strip())
            for label in "ABCDEFGHIJ"
            if rec.get(f"Wrong Answer {label}")
        )
        tasks.append(_make_task(
            f"E{number}",
            source="exam",
            db_id="awards",
            number=number,
            text=str(rec["Task"]).strip(),
            topic=str(_column(rec, "Combined Topics", "Topic") or "").strip(),
            difficulty=_as_int(_column(rec, "Difficulty")),
            gold_sql=_clean_sql(_column(rec, "Correct Answer")),
            expected_summary=str(_column(rec, "Expected Result") or ""),
            wrong_answers=wrong,
            concepts_text=_column(rec, "Concepts"),
        ))

    # Easy starter tasks for the first units (data/basic_tasks.json), after the workbook tasks.
    raw = json.loads(BASIC_TASKS_FILE.read_text(encoding="utf-8"))
    for number, rec in enumerate(raw["tasks"], start=1):
        tasks.append(_make_task(
            rec["id"],
            source="basics",
            db_id="swissdata",
            number=number,
            text=rec["text"],
            topic=rec.get("topic", ""),
            difficulty=rec.get("difficulty"),
            gold_sql=rec["solution"],
            expected_summary=rec.get("expected", ""),
            concepts_text=rec.get("concepts"),
        ))

    return tuple(tasks)


def get_task(task_id: str) -> Task:
    """Look up a task by id (case-insensitive), e.g. get_task("p5")."""
    wanted = task_id.strip().upper()
    for task in load_tasks():
        if task.id == wanted:
            return task
    raise KeyError(f"No task '{task_id}'.")
