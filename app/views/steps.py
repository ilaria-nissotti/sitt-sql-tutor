"""Step through your query: follow each clause in the order the database runs it."""

import streamlit as st

import ui
from sitt.concepts import get_concept
from sitt.database import DATABASES
from sitt.slide_picker import open_slide
from sitt.stepper import step_through
from sitt.ui.student import slide_map

# The concept behind each clause (data/concepts.json), for the explanation and the student's slide.
CLAUSE_CONCEPTS = {"FROM": "SELECT_BASICS", "WHERE": "WHERE_FILTER", "GROUP BY": "GROUP_BY",
                   "HAVING": "HAVING", "SELECT": "SELECT_BASICS"}

s = st.session_state
slides = slide_map()
s.setdefault("step_index", 0)
db_id = s.get("step_db") if s.get("step_db") in DATABASES else next(iter(DATABASES), None)
sql = s.get("step_query") or ""


def ordinal(n):
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n, 'th')}"


def move(delta):
    s.step_index = max(0, min(len(result["steps"]) - 1, s.step_index + delta))


if st.button("← Back to the task", type="tertiary"):
    st.switch_page("views/practice.py")
st.markdown("## Step through your query")
st.html('<div class="muted">The database does not run a query from top to bottom. Follow each block in '
        'the order it runs and see which rows it gets.</div>')

if not db_id:
    ui.empty("There is no practice database in this course yet.")
    st.stop()
if not sql.strip():
    ui.empty("Run a query in Practice and press “Step through your query”, or type one here.")
    db_pick = st.selectbox("Database", list(DATABASES), format_func=lambda d: DATABASES[d].title)
    new_sql = st.text_area("Query", height=150, placeholder="select ... from ...")
    if st.button("Step through this query", type="primary") and new_sql.strip():
        s.step_query, s.step_db, s.step_setup, s.step_index = new_sql, db_pick, None, 0
        st.rerun()
    st.stop()

result = step_through(sql, db_id, s.get("step_setup"))
if result["error"]:
    st.error(result["error"])
    st.code(sql, language="sql")
    st.stop()

steps = result["steps"]
i = min(s.step_index, len(steps) - 1)
step = steps[i]

cards = ""
for n, x in enumerate(steps):
    cards += (f'<div class="step{" dark" if n == i else ""}"><div class="eyebrow">Step {n + 1}</div>'
              f'<div class="mono" style="font-weight:600">{x["key"]}</div>'
              f'<div class="small muted">{ui.h(x["count"])}</div></div>')
st.html(f'<div class="stepgrid">{cards}</div>')

left, right = st.columns([1.15, 2], gap="medium")
with left:
    run_labels = {line: f"runs {ordinal(n + 1)}" for line, n in result["line_order"].items()}
    st.html('<div class="code" style="padding-bottom:0"><div class="muted" style="font-size:.75rem;'
            'padding:0 .8rem .4rem .8rem">Your query · the marked lines run now</div></div>'
            + ui.code_block(sql, step["lines"], run_labels))
    b1, b2, b3 = st.columns([1, 1.3, 1.2], vertical_alignment="center")
    b1.button("Back", on_click=move, args=(-1,), disabled=i == 0, use_container_width=True)
    b2.button("Next step", on_click=move, args=(1,), disabled=i == len(steps) - 1, type="primary",
              use_container_width=True)
    b3.html(f'<div class="small muted" style="text-align:right">Step {i + 1} of {len(steps)}</div>')
    with st.container(key="card_stepinfo"):
        st.html(f'<div class="eyebrow" style="color:#0028a5">Step {i + 1} · {step["key"]}</div>'
                f'<h4 style="margin:.2rem 0 .6rem 0;padding:0">{ui.h(step["title"])}</h4>'
                f'<div class="small muted">Gets</div><div class="small" style="margin-bottom:.5rem">{ui.h(step["gets"])}</div>'
                f'<div class="small muted">Does</div><div class="small" style="margin-bottom:.5rem">{ui.h(step["does"])}</div>'
                f'<div class="small muted">Passes on</div><div style="font-weight:700;margin-bottom:.5rem">{ui.h(step["passes"])}</div>')
        concept = CLAUSE_CONCEPTS.get(step["key"])
        if step["key"] == "FROM" and "join" in step["clause"].lower():
            concept = "INNER_JOIN"
        if concept:
            with st.expander(f"📘 {get_concept(concept).name}"):
                st.write(get_concept(concept).card)
            place = slides.intro(concept) if slides else None
            if place and st.button(f"🔍 Your slide · Lecture {place[0]}, slide {place[1]}", key=f"slide_{i}"):
                open_slide(*place)
                st.rerun()
    with st.expander("Try another query"):
        new_sql = st.text_area("Query", value=sql, height=150, label_visibility="collapsed")
        if st.button("Step through this query"):
            s.step_query, s.step_index = new_sql, 0
            st.rerun()

with right:
    with st.container(key="card_rows"):
        st.html(f'<div style="display:flex;justify-content:space-between"><b>Rows at this step</b>'
                f'<span class="small muted">{ui.h(step.get("summary") or step["headline"])}</span></div>')
        if step["kind"] == "rows":
            rows = [(r, status, "keep" if ok and step["key"] == "WHERE" else "" if ok else "gone")
                    for r, status, ok in step["rows"]]
            st.html(ui.table(step["columns"], rows, step["status_header"]))
            if step["total"] > len(rows):
                ui.empty(f"Showing the first {len(rows)} of {step['total']} rows.")
        elif step["kind"] == "groups":
            for g in step["groups"]:
                status = ""
                if g["status"]:
                    color = "#0028a5" if g["ok"] else "#9a4a07"
                    status = f'<span class="small" style="color:{color};font-weight:600">{ui.h(g["status"])}</span>'
                aggs = " · ".join(f"{ui.h(a)} = {ui.h(v)}" for a, v in g["aggs"])
                faded = "" if g["ok"] else "opacity:.55;"
                st.html(f'<div style="border:1px solid #e3e6ec;border-radius:10px;padding:.6rem .8rem;'
                        f'margin:.5rem 0;{faded}"><div style="display:flex;justify-content:space-between">'
                        f'<b class="small">Group · {ui.h(g["label"])} · {g["size"]} row{"s" if g["size"] != 1 else ""}</b>{status}</div>'
                        + ui.table(step["columns"], [(r, "", "") for r in g["rows"]])
                        + (f'<div class="small muted">… {g["size"] - len(g["rows"])} more rows</div>'
                           if g["size"] > len(g["rows"]) else "")
                        + (f'<div class="small" style="margin-top:.4rem"><b>{aggs}</b></div>' if aggs else "")
                        + "</div>")
            if step["total"] > len(step["groups"]):
                ui.empty(f"Showing the first {len(step['groups'])} of {step['total']} groups.")
        else:
            st.html('<div class="eyebrow" style="margin:.5rem 0">Final result</div>'
                    + ui.table(step["columns"], [(r, "", "") for r, *_ in step["rows"]]))
            if step["total"] > len(step["rows"]):
                ui.empty(f"Showing the first {len(step['rows'])} of {step['total']} rows.")
