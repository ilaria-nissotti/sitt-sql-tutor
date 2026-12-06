"""SITT testing page: try single tasks with any model and prompting strategy.

Start it from the repository root with:

    streamlit run scripts/app.py

The student app with Home, Practice, Theory and Game is scripts/sitt_app.py. This page is for the
team: the sidebar picks the task, the model and the strategy, and "Testing tools" can show the
reference solution and the prompt. With "Compare models" on, every hint is asked from several
models at the same time and their hints are shown side by side under the screen. The strategy
"custom (write your own)" lets you type the system prompt in the sidebar (not saved anywhere).
"Model settings" overrides temperature, top P, maximum length, penalties, reasoning effort and seed for
all models, and "Ask again" under the compared hints asks the last hint once more per model.
The practice screen itself is shared (sitt/ui/practice.py).
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import streamlit as st  # noqa: E402  (imports after the path setup on purpose)

from sitt.database import DATABASES  # noqa: E402
from sitt.slide_picker import slide_map_error, slide_picker  # noqa: E402
from sitt.tasks import load_tasks  # noqa: E402
from sitt.ui.practice import render_practice, reset_task  # noqa: E402
from sitt.ui.style import inject_css, pill, top_bar  # noqa: E402
from sitt.ui.testing import testing_sidebar  # noqa: E402

# The model, strategy, custom prompt and model settings controls are in sitt/ui/testing.py, shared with
# the design app (app/main.py, "Testing mode"). SITT_MODEL / SITT_STRATEGY preselect them.

st.set_page_config(page_title="SITT · Testing", page_icon="🗄️", layout="wide")
inject_css()

tasks = list(load_tasks())

with st.sidebar:
    # Lecture slides: read in the browser, only numbers + concept ids reach Python (see sitt/slide_picker.py).
    st.header("Lecture slides")
    st.caption("Optional. One PDF per lecture: tasks and hints then point to your own slides.")
    slide_map = slide_picker()
    if slide_map_error():
        st.error(f"Your slides could not be used: {slide_map_error()}")

    st.header("Task")
    lecture = None
    if slide_map:
        per_lecture = {n: slide_map.tasks_for_lecture(tasks, n) for n in range(1, slide_map.lectures + 1)}
        lecture = st.selectbox(
            "Practise", [None] + [n for n, ts in per_lecture.items() if ts],
            format_func=lambda n: "All tasks" if n is None
            else f"Lecture {n} ({len(per_lecture[n])} task{'s' if len(per_lecture[n]) != 1 else ''})",
            help="Tasks that use what this lecture introduces, and nothing from later lectures. Easiest first.")
    if lecture:
        options = per_lecture[lecture]
    else:
        labels = {"practice": "Practice (SwissData)", "exam": "Exam-style (Awards)", "basics": "Starter (SwissData)"}
        source = st.radio("Task set", list(labels), horizontal=True, format_func=labels.get)
        options = [t for t in tasks if t.source == source]
    task = st.selectbox("Choose a task", options,
                        format_func=lambda t: f"{t.id} · {t.text[:55]}{'…' if len(t.text) > 55 else ''}")

    choice = testing_sidebar(reset=lambda: reset_task(task))

top_bar(pill("Practice · testing mode"))
st.markdown(f'<p class="sitt-kicker">{html.escape(DATABASES[task.db_id].title)} · {html.escape(task.topic)}</p>'
            f'<div class="sitt-title">Task {task.id}</div>', unsafe_allow_html=True)

render_practice(task, choice.practice_options(slide_map))
