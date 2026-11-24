"""SITT practice page: a simple web UI for testing single tasks.

Start it from the repository root with:

    streamlit run scripts/app.py

It opens in your browser. Layout (based on the "Practice" screen of the design):

    sidebar   choose the task, the model and the prompting strategy
    left      the task, what is expected, and the database schema
    middle    query editor (Run query / Check answer) and the result table
    right     the tutor: hints for the last checked query
"""

from __future__ import annotations

import html
import re
import sys
from collections import Counter
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402  (imports after the path setup on purpose)
import streamlit as st  # noqa: E402

from sitt.checker import CheckResult, check_query, normalize_rows, statement_kind  # noqa: E402
from sitt.database import (DATABASES, QueryError, execute, new_database,  # noqa: E402
                           run_query, table_preview, table_schema)
from sitt.hints import generate_hint  # noqa: E402
from sitt.llm import LLMClient, LLMError, load_model_configs  # noqa: E402
from sitt.strategies import available_strategies  # noqa: E402
from sitt.tasks import Task, load_tasks  # noqa: E402

MAX_HINTS = 3                 # hints per task, as in the design
SHOWN_ROWS = 50               # result rows shown before "show all"
DEFAULT_STRATEGY = "chain_of_thought"

st.set_page_config(page_title="SITT · Practice", page_icon="🗄️", layout="wide")


# --------------------------------------------------------------------------- #
# Styling (colours and cards follow the design PDF)
# --------------------------------------------------------------------------- #

st.markdown("""
<style>
:root { --sitt-blue: #0b2fa0; --sitt-ink: #11151c; --sitt-muted: #6b7280; --sitt-warn: #9a4b00; }
.stApp { background: #f4f5f7; }
.block-container { padding-top: 1.2rem; max-width: 1400px; }

/* top bar */
.sitt-bar { display:flex; align-items:center; gap:.6rem; margin-bottom:.8rem; }
.sitt-logo { background:var(--sitt-blue); color:#fff; border-radius:8px; width:34px; height:34px;
             display:flex; align-items:center; justify-content:center; font-size:18px; }
.sitt-name { color:var(--sitt-blue); font-weight:700; font-size:1.3rem; }
.sitt-pill { margin-left:auto; background:#e8ecf8; color:var(--sitt-blue); border-radius:999px;
             padding:.25rem .8rem; font-size:.85rem; font-weight:600; }

/* cards = Streamlit containers with border=True */
[data-testid="stVerticalBlockBorderWrapper"] { background:#fff; border-radius:12px; }

.sitt-kicker { color:var(--sitt-muted); font-size:.75rem; font-weight:600; letter-spacing:.06em;
               text-transform:uppercase; margin:0; }
.sitt-title { font-size:1.9rem; font-weight:700; margin:.1rem 0 .6rem 0; color:var(--sitt-ink); }
.sitt-muted { color:var(--sitt-muted); font-size:.9rem; }

/* schema tables */
.sitt-table { border:1px solid #e5e7eb; border-radius:8px; margin-bottom:.6rem; overflow:hidden; }
.sitt-table-name { background:#f1f2f4; padding:.35rem .7rem; font-family:monospace; font-weight:600; }
.sitt-cols { padding:.35rem .7rem; font-family:monospace; font-size:.85rem; line-height:1.6; }
.sitt-key { text-decoration:underline; }
.sitt-tag { color:var(--sitt-muted); font-size:.75rem; }

/* query editor: dark, monospace */
.stTextArea textarea { background:var(--sitt-ink) !important; color:#e5e7eb !important;
                       font-family: ui-monospace, Consolas, monospace !important; font-size:.95rem !important;
                       caret-color:#fff; }

/* tutor bubbles */
.sitt-bubble { background:#f1f2f4; border-radius:10px; padding:.7rem .9rem; margin-bottom:.6rem; font-size:.95rem; }
.sitt-bubble-label { color:var(--sitt-muted); font-size:.72rem; font-weight:700; letter-spacing:.05em;
                     text-transform:uppercase; margin-bottom:.25rem; }
.sitt-leak { color:var(--sitt-warn); font-size:.78rem; margin-top:.35rem; }
.sitt-count-warn { color:var(--sitt-warn); font-weight:600; }
.sitt-count-ok { color:#0f7b3f; font-weight:600; }
</style>
""", unsafe_allow_html=True)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

@st.cache_resource(show_spinner=False)
def get_client(model_name: str) -> LLMClient:
    """One LLM client per model, reused across reruns of the page."""
    return LLMClient.from_name(model_name)


def task_state(task: Task) -> dict:
    """Per-task memory: last run, last check, hints. Survives switching tasks."""
    all_states = st.session_state.setdefault("tasks", {})
    return all_states.setdefault(task.id, {"sql": "", "run": None, "check": None, "checked_sql": "", "hints": []})


def expected_description(task: Task) -> str:
    """'Expected: 7 rows, columns company_name and num_orders' (computed from the gold query)."""
    if task.kind == "dml":
        return f"Expected: a statement that changes the data ({statement_kind(task.gold_sql).upper()})."
    columns, rows = run_query(task.db_id, task.gold_sql, setup_sql=task.setup_sql)
    # Only show simple column names; computed ones (e.g. SUM(...)) would give away the solution.
    names = [c for c in columns if re.fullmatch(r"\w+", c)]
    text = f"Expected: {len(rows)} row{'s' if len(rows) != 1 else ''}, {len(columns)} column{'s' if len(columns) != 1 else ''}"
    if len(names) == len(columns):
        text += " (" + ", ".join(names) + ")"
    return text + "."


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


def _unique(columns: list[str]) -> list[str]:
    """Make duplicate column names unique (e.g. two 'CYear' columns) so pandas can show them."""
    seen: Counter = Counter()
    out = []
    for c in columns:
        seen[c] += 1
        out.append(c if seen[c] == 1 else f"{c} ({seen[c]})")
    return out


def bubble(label: str, text: str, note: str = "") -> None:
    body = html.escape(text).replace("\n", "<br>")
    note_html = f'<div class="sitt-leak">{html.escape(note)}</div>' if note else ""
    st.markdown(f'<div class="sitt-bubble"><div class="sitt-bubble-label">{html.escape(label)}</div>'
                f'{body}{note_html}</div>', unsafe_allow_html=True)


# --------------------------------------------------------------------------- #
# Sidebar: task, model, strategy
# --------------------------------------------------------------------------- #

tasks = list(load_tasks())
model_configs, default_model = load_model_configs()
strategies = available_strategies()

with st.sidebar:
    st.header("Task")
    source = st.radio("Task set", ["practice", "exam"], horizontal=True,
                      format_func=lambda s: "Practice (SwissData)" if s == "practice" else "Exam-style (Awards)")
    options = [t for t in tasks if t.source == source]
    task = st.selectbox("Choose a task", options,
                        format_func=lambda t: f"{t.id} · {t.text[:55]}{'…' if len(t.text) > 55 else ''}")

    st.header("Hints")
    model_names = list(model_configs)
    model_name = st.selectbox("Model", model_names, index=model_names.index(default_model),
                              help="Models come from config/models.toml")
    strategy_names = list(strategies)
    strategy_name = st.selectbox("Prompting strategy", strategy_names,
                                 index=strategy_names.index(DEFAULT_STRATEGY) if DEFAULT_STRATEGY in strategy_names else 0,
                                 help=strategies[strategy_names[0]].description)
    st.caption(strategies[strategy_name].description)

    with st.expander("Testing tools"):
        show_solution = st.checkbox("Show reference solution")
        show_prompt = st.checkbox("Show the prompt of the last hint")
        if st.button("Reset this task", width="stretch"):
            st.session_state["tasks"].pop(task.id, None)
            st.session_state["editor_task"] = None   # reload the (now empty) query into the editor
            st.rerun()

state = task_state(task)


# --------------------------------------------------------------------------- #
# Header
# --------------------------------------------------------------------------- #

st.markdown('<div class="sitt-bar"><div class="sitt-logo">🗄</div><div class="sitt-name">SITT</div>'
            '<div class="sitt-pill">Practice · testing mode</div></div>', unsafe_allow_html=True)
st.markdown(f'<p class="sitt-kicker">{html.escape(DATABASES[task.db_id].title)} · {html.escape(task.topic)}</p>'
            f'<div class="sitt-title">Task {task.id}</div>', unsafe_allow_html=True)

left, middle, right = st.columns([1.05, 2.1, 1.25], gap="medium")


# --------------------------------------------------------------------------- #
# Left: task and schema
# --------------------------------------------------------------------------- #

with left:
    with st.container(border=True):
        st.markdown("**Task**")
        st.write(task.text)
        st.markdown(f'<span class="sitt-muted">{html.escape(expected_description(task))}<br>'
                    f'Difficulty {task.difficulty} of 10</span>', unsafe_allow_html=True)

    with st.container(border=True):
        st.markdown("**Schema**")
        st.markdown(schema_html(task.db_id), unsafe_allow_html=True)
        with st.expander("Show sample rows"):
            table = st.selectbox("Table", list(table_schema(task.db_id)), label_visibility="collapsed")
            cols, rows = table_preview(task.db_id, table)
            st.dataframe(pd.DataFrame(rows, columns=cols), hide_index=True, width="stretch")

    if show_solution:
        with st.container(border=True):
            st.markdown("**Reference solution** (testing only)")
            st.code(task.gold_sql, language="sql")


# --------------------------------------------------------------------------- #
# Middle: query editor and result
# --------------------------------------------------------------------------- #

with middle:
    with st.container(border=True):
        # One editor for all tasks. Each task's query is kept in its task state and
        # loaded into the editor when you switch to that task.
        if st.session_state.get("editor_task") != task.id:
            st.session_state["editor"] = state["sql"]
            st.session_state["editor_task"] = task.id
        sql = st.text_area("Your query", key="editor", height=170, placeholder="SELECT ...")
        state["sql"] = sql
        run_col, check_col, _ = st.columns([1, 1, 2])
        run_clicked = run_col.button("Run query", width="stretch")
        check_clicked = check_col.button("Check answer", type="primary", width="stretch")

    if run_clicked:
        state["check"] = None
        if not sql.strip():
            state["run"] = {"error": "Please write a query first."}
        elif task.kind == "select" and statement_kind(sql) != "select":
            state["run"] = {"error": "This task only needs a query that reads data (SELECT)."}
        else:
            try:
                if task.kind == "dml":
                    # Run on a throw-away copy and report how many rows changed.
                    conn = new_database(task.db_id, allow_dml=True, setup_sql=task.setup_sql)
                    try:
                        execute(conn, sql)
                        state["run"] = {"message": f"Statement ran on a temporary copy: "
                                                   f"{conn.total_changes} row(s) changed."}
                    finally:
                        conn.close()
                else:
                    cols, rows = run_query(task.db_id, sql, setup_sql=task.setup_sql)
                    state["run"] = {"columns": cols, "rows": rows}
            except QueryError as error:
                state["run"] = {"error": str(error)}

    if check_clicked:
        state["run"] = None
        state["check"] = check_query(task, sql)
        state["checked_sql"] = sql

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
                show_all = len(run["rows"]) <= SHOWN_ROWS or st.toggle(f"Show all {len(run['rows'])} rows")
                result_table(run["columns"], run["rows"], None, show_all)

    if check:
        check: CheckResult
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
                show_all = total <= SHOWN_ROWS or st.toggle(f"Show all {total} rows")
                result_table(check.columns, check.rows, labels, show_all)
                if missing:
                    st.markdown(f'<span class="sitt-muted">{missing} expected row(s) are missing from your result.</span>',
                                unsafe_allow_html=True)

            if check.correct:
                with st.expander("Compare with the reference solution"):
                    st.code(task.gold_sql, language="sql")


# --------------------------------------------------------------------------- #
# Right: tutor
# --------------------------------------------------------------------------- #

with right:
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
        else:
            bubble("Automatic check", check.message)

        for i, h in enumerate(state["hints"], start=1):
            note = f"⚠ Possible leak: {h['leak_reason']}" if h["leak"] else ""
            bubble(f"Hint {i} · {h['model']} · {h['strategy']}", h["text"], note)

        st.markdown(f"Hints used: **{len(state['hints'])} of {MAX_HINTS}**")

        can_hint = check is not None and not check.correct and len(state["hints"]) < MAX_HINTS
        label = "Get a hint" if not state["hints"] else "Next hint"
        if st.button(label, width="stretch", disabled=not can_hint):
            try:
                client = get_client(model_name)
            except LLMError as error:
                st.error(str(error))
            else:
                with st.spinner(f"Asking {model_name} ..."):
                    result = generate_hint(task, state["checked_sql"], check, strategies[strategy_name],
                                           client, tuple(h["text"] for h in state["hints"]))
                if result.error:
                    st.error(f"Could not get a hint: {result.error}")
                else:
                    state["hints"].append({
                        "text": result.hint, "model": result.model, "strategy": result.strategy,
                        "leak": result.leak_suspected, "leak_reason": result.leak_reason,
                        "prompt": result.messages, "reply": result.raw_reply,
                    })
                    st.rerun()

        if check is not None and not check.correct and len(state["hints"]) >= MAX_HINTS:
            st.caption("All hints used. Look at the rows marked 'Not expected' and try again.")

    if show_prompt and state["hints"]:
        with st.container(border=True):
            st.markdown("**Prompt of the last hint** (testing only)")
            last = state["hints"][-1]
            for m in last["prompt"]:
                with st.expander(m["role"].upper()):
                    st.text(m["content"])
            with st.expander("Full LLM reply"):
                st.text(last["reply"])
