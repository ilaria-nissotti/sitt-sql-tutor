"""Practice: one task at a time, organised by unit (design page 2)."""

import streamlit as st

from sitt.progress import solved_ids
from sitt.profile_store import get_profile
from sitt.strategies import available_strategies
from sitt.ui.practice import PracticeOptions, render_practice, reset_task
from sitt.ui.student import (MODEL, STRATEGY, all_tasks, hint_cache, hint_limit, on_solved, open_theory,
                             slide_map, summary)
from sitt.ui.style import esc
from sitt.units import load_units, tasks_in

tasks = all_tasks()
s = summary()
units = [u for u in load_units() if tasks_in(u.id, tasks)]
unit_ids = [u.id for u in units]

# Where to start: a unit/task chosen on Home or Theory, else where the student stopped.
if st.session_state.get("practice_unit") not in unit_ids:
    st.session_state["practice_unit"] = s.continue_unit.id if s.continue_unit.id in unit_ids else unit_ids[0]

top = st.columns([2.2, 1, 1, 1.2], vertical_alignment="bottom")
unit_id = top[0].selectbox("Unit", unit_ids, key="practice_unit",
                           format_func=lambda i: f"Unit {i} · {next(u.name for u in units if u.id == i)}")
unit = next(u for u in units if u.id == unit_id)
unit_tasks = tasks_in(unit.id, tasks)
ids = [t.id for t in unit_tasks]
if st.session_state.get("practice_task") not in ids:
    solved = solved_ids(get_profile())
    st.session_state["practice_task"] = next((t.id for t in unit_tasks if t.id not in solved), ids[0])
pos = ids.index(st.session_state["practice_task"])

if top[1].button("◀ Previous", width="stretch", disabled=pos == 0):
    st.session_state["practice_task"] = ids[pos - 1]
    st.rerun()
if top[2].button("Next ▶", width="stretch", disabled=pos == len(ids) - 1):
    st.session_state["practice_task"] = ids[pos + 1]
    st.rerun()
if top[3].button("📖 Theory of this unit", width="stretch"):
    open_theory(unit.id)

task = unit_tasks[pos]
progress = next(u for u in s.units if u.unit.id == unit.id)
solved = solved_ids(get_profile())

head, mastery = st.columns([3, 1.4], vertical_alignment="bottom")
with head:
    dashes = "".join(
        f'<div class="sitt-dash{" sitt-dash-done" if t.id in solved else (" sitt-dash-now" if i == pos else "")}"></div>'
        for i, t in enumerate(unit_tasks))
    st.markdown(f'<p class="sitt-kicker">Unit {unit.id} · {esc(unit.name)}</p>'
                f'<div class="sitt-title">Task {pos + 1} of {len(unit_tasks)}'
                f'{" ✓" if task.id in solved else ""}</div><div class="sitt-dashes">{dashes}</div>',
                unsafe_allow_html=True)
with mastery:
    text = ("Unit mastered" if progress.mastered
            else f"Mastery: {progress.no_hint} of {progress.needed} tasks solved without a hint")
    st.markdown(f'<div style="text-align:right" class="sitt-muted">{esc(text)}</div>', unsafe_allow_html=True)

strategies = available_strategies()
render_practice(task, PracticeOptions(
    slide_map=slide_map(), model_name=MODEL, strategy=strategies.get(STRATEGY) or next(iter(strategies.values())),
    on_solved=on_solved, hint_cache=hint_cache(), hint_limit=hint_limit(), student_id=get_profile().id))

with st.expander("Start this task again"):
    st.caption("Clears your query and the hints for this task. XP you already earned stays.")
    if st.button("Reset this task"):
        reset_task(task)
        st.rerun()
