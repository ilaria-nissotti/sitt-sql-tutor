"""The practice screen: task card + schema, query editor + result, tutor with hints.

Used by the student app (Practice tab) and the testing page (scripts/app.py):

    render_practice(task, PracticeOptions(slide_map=..., model_name=..., strategy=...,
                                          on_solved=lambda task, hints, seen: gains))

Layout (the "Practice" screen of the design):
    left      the task, what is expected, slides it is based on, the database schema
    middle    query editor with marks (Run query / Check answer) and the result table
    right     the tutor: hints for the last checked query, each with a slide link
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date

import pandas as pd
import streamlit as st

from sitt.checker import (CheckResult, check_query, describe_changes, normalize_rows, statement_effect,
                          statement_kind)
from sitt.concepts import get_concept, order_for_hint
from sitt.database import QueryError, execute, new_database, run_query, table_preview, table_schema
from sitt.diagnosis import diagnose, locate, numbered_problems
from sitt.hints import generate_hint
from sitt.llm import LLMClient, LLMError, get_model_config
from sitt.progress import solve_xp
from sitt.slide_picker import open_slide
from sitt.slides import INCIDENTAL_CONCEPTS, format_slides
from sitt.sql_editor import sql_editor
from sitt.tasks import Task

MAX_HINTS = 3                 # hints per task, as in the design
SHOWN_ROWS = 50               # result rows shown before "show all"
SAMPLE_ROWS = 2               # example rows of the expected result shown on the task card
SAMPLE_MIN_ROWS = 5           # ...only when the result has at least this many rows (small results would give it away)

# The three hint levels of self_check_ladder, as listed in the tutor (design: "1 · Guiding question ...").
HINT_LEVELS = ("What is wrong", "The idea, with a slide", "Structure of the fix")

# Short labels for the slide buttons on the task card ("LIKE · Lecture 4, slide 52").
SHORT_NAMES = {
    "SELECT_BASICS": "SELECT", "WHERE_FILTER": "WHERE", "NULL_HANDLING": "NULL", "LIKE_PATTERN": "LIKE",
    "IN_BETWEEN": "IN / BETWEEN", "ORDER_BY": "ORDER BY", "DISTINCT": "DISTINCT", "AGGREGATES": "Aggregates",
    "COUNT_DISTINCT": "COUNT DISTINCT", "GROUP_BY": "GROUP BY", "HAVING": "HAVING", "INNER_JOIN": "JOIN",
    "OUTER_JOIN": "Outer join", "SELF_JOIN": "Self join", "SUBQUERY": "Subquery",
    "CORRELATED_SUBQUERY": "Correlated subquery", "EXISTS": "EXISTS", "SET_OPERATIONS": "Set operations",
    "CASE_WHEN": "CASE", "LIMIT": "LIMIT", "CTE": "WITH", "VIEW": "Views", "RECURSIVE_CTE": "Recursive WITH",
    "DML": "INSERT / UPDATE", "DDL_KEYS": "Keys",
}


@dataclass
class PracticeOptions:
    slide_map: object = None                 # the student's SlideMap, or None
    model_name: str = ""
    strategy: object = None                  # a loaded Strategy (sitt.strategies)
    testing: bool = False                    # show model/strategy in hint labels and testing extras
    show_solution: bool = False              # testing: show the reference solution (counts as "seen")
    show_prompt: bool = False                # testing: show the prompt of the last hint
    # Called once when the task is solved: (task, hints used, solution seen) -> [(reason, xp), ...]
    on_solved: Callable | None = None
    hint_cache: object = None                # sitt.hint_cache.HintCache: same prompt -> same hint, no model call
    hint_limit: object = None                # sitt.hint_limits.DailyHintLimit: at most N hints per student/day
    student_id: str = ""                     # who the daily limit counts for
    # Testing: ask all these models for every hint at the same time and show their hints side by side.
    # Empty = one model (model_name). Each model keeps its own chain of hints.
    compare_models: tuple[str, ...] = ()
    # Testing: settings that override config/models.toml for every model, e.g. (("temperature", 0.7),).
    model_settings: tuple[tuple[str, object], ...] = ()


@st.cache_resource(show_spinner=False)
def get_client(model_name: str, settings: tuple = ()) -> LLMClient:
    """One LLM client per model (and settings), reused across reruns of the page."""
    return new_client(model_name, settings)


def new_client(model_name: str, settings: tuple = ()) -> LLMClient:
    """A fresh client; `settings` override the model's entry in config/models.toml.

    Parallel calls each get their own client: a client remembers the tokens of its last call.
    """
    return LLMClient(replace(get_model_config(model_name), **dict(settings)))


SETTING_LABELS = {"temperature": "temp", "top_p": "top-p", "max_tokens": "max tokens",
                  "frequency_penalty": "freq. penalty", "presence_penalty": "pres. penalty",
                  "reasoning_effort": "reasoning", "seed": "seed"}


def settings_label(settings: tuple) -> str:
    """Short text for hint labels, e.g. 'temp 0.7 · reasoning high'; '' = the models' own settings."""
    return " · ".join(f"{SETTING_LABELS.get(k, k)} {v}" for k, v in settings)


def task_state(task: Task) -> dict:
    """Per-task memory: last run, last check, hints. Survives switching tasks."""
    all_states = st.session_state.setdefault("tasks", {})
    return all_states.setdefault(task.id, {"sql": "", "run": None, "check": None, "checked_sql": "", "hints": []})


def reset_task(task: Task) -> None:
    """Forget the query, results and hints of a task, and show a new, empty editor."""
    st.session_state.setdefault("tasks", {}).pop(task.id, None)
    st.session_state["editor_resets"] = st.session_state.get("editor_resets", 0) + 1


# --------------------------------------------------------------------------- #
# Task card helpers
# --------------------------------------------------------------------------- #

def _rows(n: int) -> str:
    return f"{n} row{'s' if n != 1 else ''}"


def _cell(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    text = str(value)
    return text if len(text) <= 24 else text[:23] + "…"


def expected_box(task: Task) -> str:
    """HTML for the task card: what the expected result looks like (computed from the gold query).

    SELECT: the columns, the row count and, for longer results, a couple of example rows.
    Computed columns are shown as "computed value" so their formula isn't given away.
    INSERT/UPDATE/DELETE: which table changes and how many rows, e.g. "changes 1 row in Ranking (column Award)".
    """
    if task.kind == "dml":
        try:
            effect = describe_changes(statement_effect(task.db_id, task.gold_sql, task.setup_sql))
        except QueryError:
            effect = "changes the data"
        kind = statement_kind(task.gold_sql).upper()
        article = "an" if kind[0] in "AEIOU" else "a"
        return (f'<div class="sitt-expect"><b>Expected:</b> {article} {kind} statement that {html.escape(effect)}.'
                f'<div class="sitt-muted">It returns no rows; the data is checked afterwards.</div></div>')

    columns, rows = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    labels = [c if re.fullmatch(r"\w+", c) else "computed value" for c in columns]
    sample = rows[:SAMPLE_ROWS] if len(rows) >= SAMPLE_MIN_ROWS else []
    head = "".join(f"<th>{html.escape(label)}</th>" for label in labels)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(_cell(v))}</td>" for v in r) + "</tr>" for r in sample)
    if sample and len(rows) > len(sample):
        more = f"… {_rows(len(rows) - len(sample))} more"
        body += f'<tr><td colspan="{len(labels)}" class="sitt-more">{more}</td></tr>'
    elif not sample and rows:   # small result: show its shape only, the values would give the answer away
        body = "<tr>" + '<td class="sitt-more">…</td>' * len(labels) + "</tr>"
    order = "in the order the task asks for" if task.order_by else "in any order"
    return (f'<div class="sitt-expect"><b>Expected result:</b> {_rows(len(rows))}, '
            f'{len(columns)} column{"s" if len(columns) != 1 else ""}, {order}.'
            f'<table class="sitt-expect-table"><tr>{head}</tr>{body}</table>'
            f'<div class="sitt-muted">Your column names may differ; their order doesn&#39;t matter.</div></div>')


def columns_note(task: Task) -> str:
    """A sentence naming the columns the result must have, for tasks whose text doesn't say which.

    E.g. "Show the columns first_name, last_name, job_title and salary_chf." The columns come from
    the reference solution's result. Nothing is added when the text already names every column
    (also written with spaces: "company name" for company_name), or for INSERT/UPDATE/DELETE tasks.
    Computed columns without a plain name are described as "a computed value" so the formula isn't
    given away.
    """
    if task.kind != "select":
        return ""
    try:
        columns, _ = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    except QueryError:
        return ""
    text = task.text.lower()
    named = [c for c in columns if re.fullmatch(r"\w+", c)]
    computed = len(columns) - len(named)

    def mentioned(column: str) -> bool:
        return any(re.search(rf"\b{re.escape(form)}\b", text)
                   for form in {column.lower(), column.lower().replace("_", " ")})

    if not computed and all(mentioned(c) for c in named):
        return ""
    parts = named + (["a computed value"] if computed == 1 else [f"{computed} computed values"] if computed else [])
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"Show the column{'s' if len(columns) != 1 else ''} {listed}."


def schema_html(db_id: str) -> str:
    """The schema as small cards: keys underlined, foreign keys with an arrow."""
    parts = []
    for table, columns in table_schema(db_id).items():
        lines = []
        for col in columns:
            name = f'<span class="sitt-key">{col.name}</span> <span class="sitt-tag">key</span>' if col.is_key else col.name
            if col.references:
                name += f' <span class="sitt-tag">→ {col.references}</span>'
            lines.append(name)
        parts.append(f'<div class="sitt-table"><div class="sitt-table-name">{table}</div>'
                     f'<div class="sitt-cols">{"<br>".join(lines)}</div></div>')
    return "".join(parts)


# --------------------------------------------------------------------------- #
# Result helpers
# --------------------------------------------------------------------------- #

def compare_with_expected(task: Task, rows: list[tuple]) -> tuple[list[str], int]:
    """Label each student row 'Expected' or 'Not expected'; also count expected rows that are missing.

    Missing rows are only counted, not shown, so the result doesn't give away the answer.
    """
    _, gold = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    remaining = Counter(normalize_rows(gold))
    labels = []
    for row in normalize_rows(rows):
        if remaining[row] > 0:
            remaining[row] -= 1
            labels.append("Expected")
        else:
            labels.append("Not expected")
    return labels, sum(remaining.values())


def _unique(columns: list[str]) -> list[str]:
    """Make duplicate column names unique (e.g. two 'CYear' columns) so pandas can show them."""
    seen: Counter = Counter()
    out = []
    for c in columns:
        seen[c] += 1
        out.append(c if seen[c] == 1 else f"{c} ({seen[c]})")
    return out


def result_table(columns: list[str], rows: list[tuple], labels: list[str] | None, show_all: bool):
    """Result as a styled table. With labels, unexpected rows come first and are highlighted."""
    df = pd.DataFrame(rows, columns=_unique(columns))
    if labels is not None:
        df["Compared with expected"] = labels
        df = df.sort_values("Compared with expected", key=lambda s: s.eq("Expected"), kind="stable")
    if not show_all:
        df = df.head(SHOWN_ROWS)

    def highlight(row):
        bad = labels is not None and row.get("Compared with expected") == "Not expected"
        return ["background-color: #fdf0e1" if bad else "" for _ in row]

    styled = df.style.apply(highlight, axis=1)
    if labels is not None:
        styled = styled.map(lambda v: "color: #9a4b00; font-weight: 600" if v == "Not expected" else "",
                            subset=["Compared with expected"])
    st.dataframe(styled, hide_index=True, width="stretch")


# --------------------------------------------------------------------------- #
# Diagnosis helpers (code, no LLM)
# --------------------------------------------------------------------------- #

def mistake_concepts(task: Task, sql: str) -> list[str]:
    """Concepts of the diagnosed mistakes in a query, most important first."""
    try:
        found = [f.concept_id for f in diagnose(task.gold_sql, sql, task.text) if f.concept_id]
    except Exception:  # the diagnosis is a helper; a hint must never fail because of it
        found = []
    return list(dict.fromkeys(found))


def query_problems(task: Task, sql: str) -> list[tuple[str, str]]:
    """[(symbol, concept id)] for each diagnosed mistake; symbol '①' if it is marked in the query, else ''."""
    try:
        return [(sym, f.concept_id) for sym, f in numbered_problems(sql, diagnose(task.gold_sql, sql, task.text))]
    except Exception:
        return []


def editor_marks(task: Task, sql: str) -> tuple[list[tuple[int, int, str]], bool]:
    """Marks for the editor: [(start, end, '①'), ...] under the diagnosed wrong parts of a query,
    and whether something is also missing (a missing part can't be marked)."""
    try:
        findings = diagnose(task.gold_sql, sql, task.text)
    except Exception:
        return [], False
    symbols = {i: sym for i, (sym, _) in enumerate(numbered_problems(sql, findings))}
    marks = [(start, end, symbols.get(i, "")) for start, end, i in locate(sql, findings)]
    return marks, len(findings) > len(marks)


def covered_by(hint: dict) -> tuple[str, ...]:
    """Concept ids of the mistakes a hint actually talked about.

    A marked mistake counts only if the hint names its symbol (①); unmarked ones (something missing)
    always count. Hints that use no symbols at all (other strategies) count for the first three mistakes.
    """
    problems = hint.get("problems", [])
    if any(sym and sym in hint["text"] for sym, _ in problems):
        return tuple(dict.fromkeys(c for sym, c in problems if c and (not sym or sym in hint["text"])))
    return tuple(hint.get("mistakes", [])[:3])


# --------------------------------------------------------------------------- #
# Slide links
# --------------------------------------------------------------------------- #

def show_slide_button(place: tuple[int, int], key: str, label: str = "") -> None:
    """Button that opens a slide large over the page (drawn from the student's own PDF)."""
    text = f"🔍 {label + ' · ' if label else 'Open '}Lecture {place[0]}, slide {place[1]}"
    if st.button(text, key=key, width="stretch"):
        open_slide(*place)
        st.rerun()


def show_alternatives(slide_map, concept: str, key: str) -> None:
    """Small buttons for the next best slides of a concept, in case the first one isn't the right one."""
    places = slide_map.alternatives(concept) if slide_map else []
    if not places:
        return
    cols = st.columns([1.1] + [1] * len(places))
    cols[0].markdown('<span class="sitt-muted">Also:</span>', unsafe_allow_html=True)
    for col, (lec, slide) in zip(cols[1:], places):
        if col.button(f"slide {slide}", key=f"{key}_{lec}_{slide}", width="stretch",
                      help=f"Lecture {lec}, slide {slide}"):
            open_slide(lec, slide)
            st.rerun()


def hint_link(slide_map, hint: dict, task: Task, already_linked: list[str]) -> str:
    """Under a hint: a link to the slide that explains what this hint is about, or a concept card.

    Chosen by code, not by the LLM: from the diagnosed mistakes, preferring the one the hint mentions
    and not repeating the earlier hints' slide when the hint has moved on. Returns the linked concept.
    A hint that talks about several marked parts ("① ... ② ...") gets one link per part.
    """
    named = [(sym, c) for sym, c in hint.get("problems", []) if sym and c and sym in hint["text"]]
    if len(named) >= 2:
        shown = []
        for sym, c in named:
            if c in shown:
                continue
            shown.append(c)
            place = slide_map.link_for([c]) if slide_map else None
            if place:
                st.markdown(f'<span class="sitt-muted">📖 {sym} {html.escape(get_concept(c).name)}</span>',
                            unsafe_allow_html=True)
                show_slide_button(place[1:], key=f"hint_slide_{task.id}_{hint['n']}_{c}")
                show_alternatives(slide_map, c, key=f"hint_alt_{task.id}_{hint['n']}_{c}")
            else:
                with st.expander(f"📘 {sym} {get_concept(c).name}"):
                    st.write(get_concept(c).card)
        return shown[-1]
    fallback = [c for c in reversed(task.concepts) if c not in INCIDENTAL_CONCEPTS]
    concepts = order_for_hint(hint["text"], hint.get("mistakes", []), fallback, already_linked)
    link = slide_map.link_for(concepts) if slide_map else None
    if link:
        concept, lec, slide = link
        st.markdown(f'<span class="sitt-muted">📖 {html.escape(get_concept(concept).name)}: '
                    f'your Lecture {lec}, slide {slide}</span>', unsafe_allow_html=True)
        show_slide_button((lec, slide), key=f"hint_slide_{task.id}_{hint['n']}")
        show_alternatives(slide_map, concept, key=f"hint_alt_{task.id}_{hint['n']}")
        return concept
    if concepts:
        with st.expander(f"📘 {get_concept(concepts[0]).name}"):
            st.write(get_concept(concepts[0]).card)
        return concepts[0]
    return ""


def bubble(label: str, text: str, note: str = "", css: str = "") -> None:
    body = html.escape(text).replace("\n", "<br>")
    note_html = f'<div class="sitt-leak">{html.escape(note)}</div>' if note else ""
    st.markdown(f'<div class="sitt-bubble {css}"><div class="sitt-bubble-label">{html.escape(label)}</div>'
                f'{body}{note_html}</div>', unsafe_allow_html=True)


# --------------------------------------------------------------------------- #
# The screen
# --------------------------------------------------------------------------- #

def render_practice(task: Task, opts: PracticeOptions) -> None:
    """Draw the three columns for one task (the caller draws the header above)."""
    state = task_state(task)
    if opts.show_solution:
        state["solution_seen"] = True
    left, middle, right = st.columns([1.05, 2.1, 1.25], gap="medium")
    with left:
        _task_card(task, opts)
    with middle:
        _editor_and_result(task, state, opts)
    with right:
        _tutor(task, state, opts)
    if any("compare" in h for h in state["hints"]):
        _model_comparison(task, state, opts)


def _task_card(task: Task, opts: PracticeOptions) -> None:
    slide_map = opts.slide_map
    with st.container(border=True):
        st.markdown("**Task**")
        st.write(task.text)
        st.markdown(expected_box(task), unsafe_allow_html=True)
        st.markdown(f'<span class="sitt-muted">Difficulty {task.difficulty} of 10</span>', unsafe_allow_html=True)
        if slide_map:
            # One button per concept of the task that the slides introduce, e.g. "LIKE · Lecture 4, slide 52".
            lecture_of_task = slide_map.task_lecture(task)
            places = [(c, slide_map.intro(c)) for c in task.concepts if c not in INCIDENTAL_CONCEPTS]
            places = [(c, p) for c, p in places if p]
            if places:
                st.markdown(f"📖 **Based on your slides:** {format_slides(sorted({p for _, p in places}))}")
                for c, p in sorted(places, key=lambda cp: (cp[1][0] != lecture_of_task, cp[1])):
                    show_slide_button(p, key=f"task_slide_{task.id}_{c}", label=SHORT_NAMES.get(c, c.title()))

    with st.container(border=True):
        st.markdown("**Schema**")
        st.markdown(schema_html(task.db_id), unsafe_allow_html=True)
        with st.expander("Show sample rows"):
            table = st.selectbox("Table", list(table_schema(task.db_id)), label_visibility="collapsed",
                                 key=f"sample_table_{task.id}")
            cols, rows = table_preview(task.db_id, table)
            st.dataframe(pd.DataFrame(rows, columns=cols), hide_index=True, width="stretch")

    if opts.show_solution:
        with st.container(border=True):
            st.markdown("**Reference solution** (testing only)")
            st.code(task.gold_sql, language="sql")


def _editor_and_result(task: Task, state: dict, opts: PracticeOptions) -> None:
    with st.container(border=True):
        # One editor per task (and a new one after "Reset this task"); the query is kept in the task state.
        # After "Check answer", the wrong parts of the checked query are marked in the editor itself.
        marks, missing = [], False
        if state["check"] is not None and not state["check"].correct:   # also for errors: the hints refer to the marks
            marks, missing = editor_marks(task, state["checked_sql"])
        editor_key = f"editor_{task.id}_{st.session_state.get('editor_resets', 0)}"
        sql = sql_editor(editor_key, value=state["sql"], marks=marks, marked_text=state["checked_sql"],
                         missing=missing)
        state["sql"] = sql
        run_col, check_col, _ = st.columns([1.1, 1.3, 1.2])
        run_clicked = run_col.button("Run query", width="stretch", key=f"run_{task.id}")
        check_clicked = check_col.button("Check answer", type="primary", width="stretch", key=f"check_{task.id}")

    if run_clicked:
        state["check"] = None
        state["run"] = _run(task, sql)

    if check_clicked:
        state["run"] = None
        state["check"] = check_query(task, sql)
        state["checked_sql"] = sql
        if state["check"].correct and opts.on_solved and "gains" not in state:
            state["gains"] = opts.on_solved(task, len(state["hints"]), bool(state.get("solution_seen")))
        st.rerun()   # draw the editor again, now with the marks

    run, check = state["run"], state["check"]
    if run:
        with st.container(border=True):
            st.markdown("**Your result**")
            if "error" in run:
                st.error(run["error"])
            elif "message" in run:
                st.info(run["message"])
            else:
                st.markdown(f'<span class="sitt-muted">{len(run["rows"])} row(s) returned. '
                            f'Use <b>Check answer</b> to compare with the expected result.</span>',
                            unsafe_allow_html=True)
                show_all = len(run["rows"]) <= SHOWN_ROWS or st.toggle(f"Show all {len(run['rows'])} rows",
                                                                         key=f"all_run_{task.id}")
                result_table(run["columns"], run["rows"], None, show_all)

    if check:
        _check_result(task, check)


def _run(task: Task, sql: str) -> dict:
    if not sql.strip():
        return {"error": "Please write a query first."}
    if task.kind == "select" and statement_kind(sql) != "select":
        return {"error": "This task only needs a query that reads data (SELECT)."}
    try:
        if task.kind == "dml":
            # Run on a throw-away copy and report how many rows changed.
            conn = new_database(task.db_id, allow_dml=True, setup_sql=task.setup_sql)
            try:
                execute(conn, sql)
                return {"message": f"Statement ran on a temporary copy: {conn.total_changes} row(s) changed."}
            finally:
                conn.close()
        cols, rows = run_query(task.db_id, sql, setup_sql=task.setup_sql)
        return {"columns": cols, "rows": rows}
    except QueryError as error:
        return {"error": str(error)}


def _check_result(task: Task, check: CheckResult) -> None:
    with st.container(border=True):
        head, counts = st.columns([1, 1])
        head.markdown("**Your result**")
        if check.got_count is not None and check.expected_count is not None:
            css = "sitt-count-ok" if check.got_count == check.expected_count else "sitt-count-warn"
            counts.markdown(f'<div style="text-align:right" class="{css}">{check.got_count} rows returned · '
                            f'{check.expected_count} expected</div>', unsafe_allow_html=True)

        if check.correct:
            st.success(check.message)
        elif check.status == "error":
            st.error(check.message)
        else:
            st.warning(check.message)

        if check.columns:
            labels, missing = None, 0
            same_width = check.expected_columns in (None, check.got_columns)
            if not check.correct and same_width and check.status != "wrong_order":
                labels, missing = compare_with_expected(task, check.rows)
                st.markdown('<span class="sitt-muted">Rows that are not expected are listed first.</span>',
                            unsafe_allow_html=True)
            total = check.got_count or 0
            show_all = total <= SHOWN_ROWS or st.toggle(f"Show all {total} rows", key=f"all_check_{task.id}")
            result_table(check.columns, check.rows, labels, show_all)
            if missing:
                st.markdown(f'<span class="sitt-muted">{missing} expected row(s) are missing from your result.</span>',
                            unsafe_allow_html=True)

        if check.correct:
            with st.expander("Compare with the reference solution"):
                st.code(task.gold_sql, language="sql")


def _tutor(task: Task, state: dict, opts: PracticeOptions) -> None:
    with st.container(border=True):
        st.markdown("**Tutor**")
        st.markdown('<span class="sitt-muted">Gives hints, never the full solution</span>', unsafe_allow_html=True)

        check = state["check"]
        if check is None:
            bubble("Tutor", "Write a query and click Check answer. If it's not right yet, I can give you hints.")
        elif check.correct:
            used = len(state["hints"])
            bubble("Tutor", "Well done, that's correct!"
                   + (" And without any hints." if used == 0 else f" You used {used} hint(s)."))
            gains = state.get("gains") or []
            if gains and sum(xp for _, xp in gains):
                lines = "\n".join(f"+{xp} XP · {reason}" for reason, xp in gains if xp)
                bubble("XP earned", lines, css="sitt-bubble-xp")
            elif opts.on_solved and "gains" in state and not gains:
                bubble("XP", "You solved this task before, so there is no new XP for it.")
        else:
            bubble("Automatic check", check.message)

        linked: list[str] = []
        for i, h in enumerate(state["hints"], start=1):
            if "compare" in h:
                answered = sum(1 for r in h["compare"].values() if not r.get("error"))
                bubble(f"Hint {i} · {answered} of {len(h['compare'])} models",
                       "The hints of each model are shown side by side below the editor.")
                linked.append("")
                continue
            note =f"⚠ Possible leak: {h['leak_reason']}" if h["leak"] and opts.testing else ""
            extras = "".join(f" · {x}" for x in (h.get("settings"), "from cache" if h.get("cached") else "") if x)
            label = f"Hint {i} · {h['model']} · {h['strategy']}{extras}" if opts.testing else f"Hint {i}"
            bubble(label, h["text"], note)
            linked.append(hint_link(opts.slide_map, {**h, "n": i}, task, linked))

        used = len(state["hints"])
        head = f"Hints used: **{used} of {MAX_HINTS}**"
        if opts.on_solved and not (check is not None and check.correct):
            head += f" · Solve now: **+{solve_xp(used, bool(state.get('solution_seen')))} XP**"
        st.markdown(head)
        st.markdown('<div class="sitt-levels">' + "<br>".join(
            f'<span class="{"sitt-level-used" if i < used else "sitt-level-open"}">'
            f'{"●" if i < used else "○"} {i + 1} · {name}{" (used)" if i < used else ""}</span>'
            for i, name in enumerate(HINT_LEVELS)) + "</div>", unsafe_allow_html=True)

        can_hint = check is not None and not check.correct and used < MAX_HINTS
        limit_reached = False
        if opts.hint_limit is not None:
            left = opts.hint_limit.left(opts.student_id, date.today())
            limit_reached = left == 0
            st.markdown(f'<span class="sitt-muted">Hints left today: {left} of {opts.hint_limit.per_day}</span>',
                        unsafe_allow_html=True)
        label = "Get a hint" if not state["hints"] else "Next hint"
        if st.button(label, width="stretch", disabled=not can_hint or limit_reached, key=f"hint_{task.id}"):
            _ask_for_hint(task, state, check, opts)
        if limit_reached and can_hint:
            st.caption("You have used all your hints for today. The marks in your query and the check message "
                       "still help, and tomorrow you get new hints.")

        if check is not None and not check.correct and used >= MAX_HINTS:
            st.caption("All hints used. Look at the rows marked 'Not expected' and try again.")

    if opts.show_prompt and state["hints"]:
        with st.container(border=True):
            st.markdown("**Prompt of the last hint** (testing only)")
            last = state["hints"][-1]
            for m in last["prompt"]:
                with st.expander(m["role"].upper()):
                    st.text(m["content"])
            with st.expander("Full LLM reply"):
                st.text(last["reply"])


def _hint_entry(task: Task, sql: str, result, settings: str = "") -> dict:
    """What the tutor keeps of one generated hint (`settings`: label of the model settings used)."""
    return {
        "text": result.hint, "model": result.model, "strategy": result.strategy,
        "leak": result.leak_suspected, "leak_reason": result.leak_reason,
        "prompt": result.messages, "reply": result.raw_reply,
        "mistakes": mistake_concepts(task, sql),
        "problems": query_problems(task, sql),
        "sql": sql, "cached": result.cached,
        "seconds": result.seconds, "tokens": result.prompt_tokens + result.reply_tokens,
        "error": result.error, "settings": settings,
    }


def _ask_for_hint(task: Task, state: dict, check: CheckResult, opts: PracticeOptions) -> None:
    if opts.compare_models:
        _ask_models_in_parallel(task, state, check, opts)
        return
    try:
        client = get_client(opts.model_name, opts.model_settings)
    except (LLMError, TypeError) as error:
        st.error(str(error))
        return
    with st.spinner("Thinking about a hint ..." if not opts.testing else f"Asking {opts.model_name} ..."):
        result = generate_hint(task, state["checked_sql"], check, opts.strategy, client,
                               tuple(h["text"] for h in state["hints"]),
                               tuple(covered_by(h) for h in state["hints"]), cache=opts.hint_cache)
    if result.error:
        st.error(f"Could not get a hint: {result.error}")
        return
    if opts.hint_limit is not None:
        opts.hint_limit.record(opts.student_id, date.today())
    state["hints"].append(_hint_entry(task, state["checked_sql"], result, settings_label(opts.model_settings)))
    st.rerun()


# --------------------------------------------------------------------------- #
# Testing: several models at once
# --------------------------------------------------------------------------- #

def _model_history(hints: list[dict], model: str) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """The earlier hints as this model gave them (its own chain), for the next hint of the same model.

    For a round where the model failed, or one asked without comparing, the hint shown in that round is used.
    """
    earlier = [h["compare"].get(model) if "compare" in h else None for h in hints]
    chain = [own if own and not own.get("error") else h for own, h in zip(earlier, hints)]
    return tuple(h["text"] for h in chain), tuple(covered_by(h) for h in chain)


def _ask_in_parallel(task: Task, sql: str, check: CheckResult, hints: list[dict], opts: PracticeOptions,
                     models: list[str], repeats: int = 1) -> dict[str, list[dict]]:
    """Ask every model `repeats` times for the hint that follows `hints`, all calls at the same time.

    Each call gets its own client (one thread each), so the threads share nothing.
    Returns {model: [hint entry, ...]}; an entry with "error" set stands for a failed call.
    """
    label = settings_label(opts.model_settings)
    entries: dict[str, list[dict]] = {m: [] for m in models}
    jobs = []
    for model in models:
        try:
            clients = [new_client(model, opts.model_settings) for _ in range(repeats)]
        except (LLMError, TypeError) as error:
            entries[model] = [{"model": model, "text": "", "error": str(error)}] * repeats
            continue
        previous, problems = _model_history(hints, model)
        jobs += [(model, client, previous, problems) for client in clients]

    def ask(job):
        model, client, previous, problems = job
        return generate_hint(task, sql, check, opts.strategy, client, previous, problems, cache=opts.hint_cache)

    names = ", ".join(dict.fromkeys(job[0] for job in jobs))
    times = f" ({repeats} times each)" if repeats > 1 else ""
    with st.spinner(f"Asking {names}{times} at the same time ..."):
        with ThreadPoolExecutor(max_workers=max(len(jobs), 1)) as pool:
            for job, result in zip(jobs, pool.map(ask, jobs)):
                entries[job[0]].append(_hint_entry(task, sql, result, label))
    return entries


def _ask_models_in_parallel(task: Task, state: dict, check: CheckResult, opts: PracticeOptions) -> None:
    """One hint per model, all models asked at the same time.

    A model that fails shows its error in its column; the round counts as a hint as soon as one model answered.
    """
    found = _ask_in_parallel(task, state["checked_sql"], check, state["hints"], opts, list(opts.compare_models))
    entries = {model: results[0] for model, results in found.items()}   # keeps the order chosen in the sidebar
    answered = [e for e in entries.values() if not e.get("error")]
    if not answered:
        st.error("No model could give a hint: "
                 + "; ".join(f"{m}: {e['error']}" for m, e in entries.items()))
        return
    if opts.hint_limit is not None:
        opts.hint_limit.record(opts.student_id, date.today())
    # The first model that answered stands for the round (hint count, "prompt of the last hint").
    state["hints"].append({**answered[0], "compare": entries})
    st.rerun()


def _ask_again(task: Task, state: dict, opts: PracticeOptions) -> None:
    """Ask the last hint once more per model, with the current settings.

    Same query and same earlier hints as the original, so only the model's randomness (and any changed
    settings) make the difference. These extra hints don't count as hints used.
    """
    last = state["hints"][-1]
    sql = last["sql"]
    found = _ask_in_parallel(task, sql, check_query(task, sql), state["hints"][:-1], opts,
                             list(last["compare"]))
    for model, results in found.items():
        last.setdefault("again", {}).setdefault(model, []).extend(results)
    st.rerun()


def _hint_bubble(title: str, entry: dict, show_prompt: bool) -> None:
    """One model's hint in the comparison, with time, tokens, settings and a leak warning."""
    if entry.get("error"):
        st.error(f"{title}: {entry['error']}")
        return
    facts = [f"{entry['seconds']:.1f} s", f"{entry['tokens']} tokens", entry.get("settings", ""),
             "from cache" if entry.get("cached") else ""]
    note = f"⚠ Possible leak: {entry['leak_reason']}" if entry["leak"] else ""
    bubble(" · ".join([title] + [f for f in facts if f]), entry["text"], note)
    if show_prompt:
        with st.expander(f"Prompt and reply ({title.lower()})"):
            for m in entry["prompt"]:
                st.caption(m["role"].upper())
                st.text(m["content"])
            st.caption("FULL LLM REPLY")
            st.text(entry["reply"])


def _model_comparison(task: Task, state: dict, opts: PracticeOptions) -> None:
    """Full width under the screen: one column per model, its hints round by round."""
    models = list(dict.fromkeys(m for h in state["hints"] if "compare" in h for m in h["compare"]))
    with st.container(border=True):
        head, again = st.columns([3, 1])
        head.markdown("**Hints per model** (testing only)")
        head.markdown(f'<span class="sitt-muted">All models were asked at the same time with the strategy '
                      f'{html.escape(state["hints"][-1]["strategy"])}. Each model continues its own hints.</span>',
                      unsafe_allow_html=True)
        last = state["hints"][-1]
        if "compare" in last and again.button(
                f"🔁 Ask hint {len(state['hints'])} again", width="stretch",
                key=f"again_{task.id}",
                help="Same query, same earlier hints, current strategy and model settings. Shows how much "
                     "the hints vary (e.g. with a higher temperature). Doesn't count as a hint used."):
            _ask_again(task, state, opts)
        for column, model in zip(st.columns(len(models), gap="medium"), models):
            with column:
                st.markdown(f"**{model}**")
                for i, h in enumerate(state["hints"], start=1):
                    own = h.get("compare", {}).get(model)
                    if own is None:
                        continue
                    _hint_bubble(f"Hint {i}", own, opts.show_prompt)
                    for k, extra in enumerate(h.get("again", {}).get(model, []), start=1):
                        _hint_bubble(f"Hint {i} · again {k}", extra, opts.show_prompt)
