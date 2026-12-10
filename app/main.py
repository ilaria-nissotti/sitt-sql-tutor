"""SITT student app in the full design: Home, Practice, Theory, Game and the query step-through.

Start it from the repository root with:

    streamlit run app/main.py

The screens follow the design PDF and contain no course data. Everything they show comes from
the sitt package: tasks and databases (sitt.tasks, sitt.database), units (sitt.units), progress
computed from the student's events (sitt.progress, kept in the browser by sitt.profile_store),
hints (sitt.hints with SITT_MODEL / SITT_STRATEGY) and the student's own slides (sitt.slide_picker).

Testing mode (sidebar, on by default): the same model, strategy, custom prompt, model settings and
"Compare models" controls as the testing page scripts/app.py (shared in sitt.ui.testing). Practice then
asks hints exactly like the testing page: model and strategy in the hint labels, leak warnings, models
side by side with "Ask again", and no XP, hint cache or daily hint limit. For a deployment for
students, set SITT_TESTING=off: the switch is then hidden and the app is the plain student app.
"""

import os
import sys
from pathlib import Path

# Make the `sitt` package in src/ importable when this app is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import streamlit as st  # noqa: E402

import sitti  # noqa: E402
import ui  # noqa: E402
from sitt.profile_store import sync_profile  # noqa: E402
from sitt.slide_picker import slide_map_error, slide_picker  # noqa: E402
from sitt.ui.student import all_tasks  # noqa: E402
from sitt.ui.testing import remember, testing_sidebar  # noqa: E402
from sitt.units import load_units, tasks_in  # noqa: E402

# SITT_TESTING=off (or 0/false/no) hides "Testing mode", e.g. for the app the students use.
TESTING_ALLOWED = os.environ.get("SITT_TESTING", "on").strip().lower() not in ("off", "0", "false", "no")

ui.setup_page()

pages = [
    st.Page("views/home.py", title="Home", url_path="home", default=True),
    st.Page("views/practice.py", title="Practice", url_path="practice"),
    st.Page("views/theory.py", title="Theory", url_path="theory"),
    st.Page("views/game.py", title="Game", url_path="game"),
    st.Page("views/steps.py", title="Step through your query", url_path="steps"),
]
page = st.navigation(pages, position="hidden")

# Active Recall notes (Theory) last only while you stay on Theory: another page clears them.
if page.url_path != "theory":
    for k in [k for k in st.session_state if str(k).startswith("recall_note_")]:
        del st.session_state[k]


def jump_to_task():
    """Testing: open the chosen task (any task, by id) at its unit on the Practice screen."""
    task_id = st.session_state.get("testing_jump")
    unit = next((u for u in load_units() if any(t.id == task_id for t in tasks_in(u.id, all_tasks()))), None)
    if unit is not None:
        st.session_state["practice_unit"], st.session_state["practice_task"] = unit.id, task_id
        st.session_state["_testing_go_practice"] = True


with st.sidebar:
    # Lecture slides are read in the browser; only slide numbers and concept ids reach Python.
    st.header("Lecture slides")
    st.caption("Optional. One PDF per lecture: topics, tasks and hints then point to your own slides. "
               "Your slides stay on your computer.")
    slide_picker()
    if slide_map_error():
        st.error(f"Your slides could not be used: {slide_map_error()}")

    testing = False
    if TESTING_ALLOWED:
        st.header("Testing")
        testing = st.toggle("Testing mode", value=True, key="testing_mode",
                            help="Choose the model, strategy and settings for hints, compare models side by "
                                 "side, see the prompt. Off = the app exactly as students see it.")
    if testing:
        tasks = all_tasks()
        st.selectbox("Jump to task", [t.id for t in tasks], index=None, key="testing_jump",
                     placeholder="Any task by id, e.g. E13", on_change=jump_to_task,
                     format_func=lambda i: next(f"{t.id} · {t.text[:45]}{'…' if len(t.text) > 45 else ''}"
                                                for t in tasks if t.id == i))
    # Kept in the session so the screens (Practice, the chats) use it in this run.
    remember(testing_sidebar() if testing else None)

if st.session_state.pop("_testing_go_practice", False) and page.url_path != "practice":
    st.switch_page("views/practice.py")

sitti.welcome()

ui.top_bar()
page.run()

# After the page, so whatever it changed (a solved task, a nickname) is saved in the browser in this run.
sync_profile()
sitti.review_store()        # the last "Wrap up", kept in the browser for the next welcome
