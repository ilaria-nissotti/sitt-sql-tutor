"""Building blocks shared by all prompting strategies.

A strategy decides *how* we ask the LLM for a hint. The *facts* we give it
are always the same and are prepared here:

* `HintContext`     everything known about the student's attempt
* `SYSTEM_RULES`    the tutor's ground rules (hints, never solutions)
* `describe_case()` the attempt written out as text for the prompt

Strategies can use these pieces as they are, change them, or ignore them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sitt.checker import CheckResult
from sitt.database import compact_schema, schema_text, tables_in
from sitt.tasks import Task


@dataclass(frozen=True)
class HintContext:
    """Everything a strategy may use to build its prompt."""

    task: Task                     # the exercise (text, gold solution, database, ...)
    student_sql: str               # what the student submitted
    check: CheckResult             # what the checker found (error message, row differences, ...)
    previous_hints: tuple[str, ...] = field(default_factory=tuple)  # hints already given for this task
    # For each earlier hint: the concept ids of the mistakes it was about (same order as previous_hints).
    # Lets a strategy go one step further per mistake; empty when unknown (e.g. in the evaluation).
    previous_problems: tuple[tuple[str, ...], ...] = field(default_factory=tuple)

    @property
    def schema(self) -> str:
        """Plain-text schema of the task's database."""
        return schema_text(self.task.db_id)


SYSTEM_RULES = """\
You are SITT, a patient SQL tutor for university students.
A student is working on an SQL exercise and their query is not correct yet.
Your job is to write ONE hint that helps them find and fix the mistake themselves.

Rules:
- Never give the full corrected query, and never write the corrected clause or condition.
- Do not reveal the reference solution, even if the student asks.
- Point at the actual mistake in the student's query, not at a made-up one.
- Keep it short: at most 3 sentences.
- Be encouraging and speak to the student directly ("you").
- If hints were already given, do not repeat them; go one small step further.
- You have no tools (no code execution, no browsing): answer directly in plain text."""


def _format_rows(rows: list[tuple], limit: int = 5) -> str:
    return "\n".join(f"  {row}" for row in rows[:limit])


def describe_check(check: CheckResult) -> str:
    """What the automatic checker found, written for the LLM."""
    lines = [f"Checker verdict: {check.status}", f"Checker message: {check.message}"]
    if check.expected_count is not None and check.got_count is not None:
        lines.append(f"Rows expected: {check.expected_count}, rows returned by the student: {check.got_count}")
    if check.expected_columns is not None and check.got_columns is not None \
            and check.expected_columns != check.got_columns:
        lines.append(f"Columns expected: {check.expected_columns}, columns returned: {check.got_columns}")
    if check.missing:
        lines.append("Examples of rows the student's query is MISSING:\n" + _format_rows(check.missing))
    if check.extra:
        lines.append("Examples of rows the student's query returns but SHOULD NOT:\n" + _format_rows(check.extra))
    for table, diff in check.table_diffs.items():
        lines.append(f"Table {table} after the student's statement: "
                     f"{diff['missing_count']} expected row(s) missing, {diff['extra_count']} unexpected row(s)")
    return "\n".join(lines)


#: Ways to include the database schema in a prompt, from most to fewest tokens.
SCHEMA_MODES = ("full", "compact", "relevant", "none")


def schema_for_prompt(ctx: HintContext, mode: str = "relevant") -> str:
    """The schema text for a prompt.

    Modes (approximate size for the awards database):
        "full"      all tables as CREATE TABLE statements + workbook notes  (~420 tokens)
        "compact"   all tables, one line each                               (~120 tokens)
        "relevant"  one line each, only tables used in the reference solution
                    or the student's query                                  (~60-120 tokens)
        "none"      no schema                                               (0 tokens)
    """
    if mode == "full":
        return ctx.schema
    if mode == "compact":
        return compact_schema(ctx.task.db_id)
    if mode == "relevant":
        tables = tables_in(ctx.task.db_id, ctx.task.gold_sql, ctx.student_sql)
        return compact_schema(ctx.task.db_id, tables)
    if mode == "none":
        return ""
    raise ValueError(f"Unknown schema mode '{mode}'. Use one of {SCHEMA_MODES}.")


def describe_case(ctx: HintContext, include_solution: bool = True, schema: str = "relevant") -> str:
    """The student's attempt as one text block for the prompt.

    Args:
        include_solution: add the reference solution (marked as confidential). It
            helps the LLM find the real mistake but raises the risk of leaking it.
        schema: how much of the database schema to include, see `schema_for_prompt`.
            "relevant" (default) uses the fewest tokens while keeping what's needed.
    """
    parts = []
    schema_text_ = schema_for_prompt(ctx, schema)
    if schema_text_:
        parts.append(f"## Database schema\n{schema_text_}")
    parts.append(f"## Exercise\n{ctx.task.text}")
    parts.append(f"## Student's query\n```sql\n{ctx.student_sql.strip()}\n```")
    parts.append(f"## Automatic check\n{describe_check(ctx.check)}")
    if include_solution:
        parts.append("## Reference solution (CONFIDENTIAL: for your diagnosis only, never reveal it)\n"
                     f"```sql\n{ctx.task.gold_sql}\n```")
    if ctx.previous_hints:
        given = "\n".join(f"{i}. {h}" for i, h in enumerate(ctx.previous_hints, 1))
        parts.append(f"## Hints already given\n{given}")
    return "\n\n".join(parts)
