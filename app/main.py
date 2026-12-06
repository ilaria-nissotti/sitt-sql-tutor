"""SITT student app in the full design: Home, Practice, Theory, Game and the query step-through.

Start it from the repository root with:

    streamlit run app/main.py

The screens follow the design PDF and contain no course data. Everything they show comes from
the sitt package: tasks and databases (sitt.tasks, sitt.database), units (sitt.units), progress
computed from the student's events (sitt.progress, kept in the browser by sitt.profile_store),
hints (sitt.hints with SITT_MODEL / SITT_STRATEGY) and the student's own slides (sitt.slide_picker).
"""

import sys
from pathlib import Path

# Make the `sitt` package in src/ importable when this app is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import streamlit as st  # noqa: E402

import ui  # noqa: E402
from sitt.profile_store import sync_profile  # noqa: E402
from sitt.slide_picker import slide_map_error, slide_picker  # noqa: E402

ui.setup_page()

pages = [
    st.Page("views/home.py", title="Home", url_path="home", default=True),
    st.Page("views/practice.py", title="Practice", url_path="practice"),
    st.Page("views/theory.py", title="Theory", url_path="theory"),
    st.Page("views/game.py", title="Game", url_path="game"),
    st.Page("views/steps.py", title="Step through your query", url_path="steps"),
]
page = st.navigation(pages, position="hidden")

with st.sidebar:
    # Lecture slides are read in the browser; only slide numbers and concept ids reach Python.
    st.header("Lecture slides")
    st.caption("Optional. One PDF per lecture: topics, tasks and hints then point to your own slides. "
               "Your slides stay on your computer.")
    slide_picker()
    if slide_map_error():
        st.error(f"Your slides could not be used: {slide_map_error()}")

ui.top_bar()
page.run()

# After the page, so whatever it changed (a solved task, a nickname) is saved in the browser in this run.
sync_profile()
