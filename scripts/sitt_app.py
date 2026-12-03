"""SITT student app: Home, Practice, Theory and Game.

Start it from the repository root with:

    streamlit run scripts/sitt_app.py

Pages are in scripts/sitt_pages/. This file runs before every page: it draws the top bar
(streak and XP), the slide upload in the sidebar, and at the end saves the progress profile in the
student's browser. (The team's testing page with model/strategy pickers is scripts/app.py.)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import streamlit as st  # noqa: E402

from sitt.profile_store import sync_profile  # noqa: E402
from sitt.slide_picker import slide_map_error, slide_picker  # noqa: E402
from sitt.ui.student import summary  # noqa: E402
from sitt.ui.style import inject_css, pill, top_bar  # noqa: E402

PAGES = Path(__file__).resolve().parent / "sitt_pages"

st.set_page_config(page_title="SITT · SQL tutor", page_icon="🗄️", layout="wide")
inject_css()

pages = st.navigation([
    st.Page(PAGES / "home.py", title="Home", icon=":material/home:", default=True),
    st.Page(PAGES / "practice.py", title="Practice", icon=":material/terminal:"),
    st.Page(PAGES / "theory.py", title="Theory", icon=":material/menu_book:"),
    st.Page(PAGES / "game.py", title="Game", icon=":material/emoji_events:"),
], position="top")

with st.sidebar:
    # Lecture slides: read in the browser, only numbers + concept ids reach Python (see sitt/slide_picker.py).
    st.header("Lecture slides")
    st.caption("Optional. One PDF per lecture: topics, tasks and hints then point to your own slides.")
    slide_picker()
    if slide_map_error():
        st.error(f"Your slides could not be used: {slide_map_error()}")

s = summary()
streak_text = f"🔥 {s.streak}-day streak" if s.streak else "🔥 No streak yet"
top_bar(pill(streak_text, flame=True) + pill(f"{s.xp_total:,} XP"))

pages.run()

# After the page, so whatever the page changed (a solved task, a nickname) is saved in this run.
sync_profile()
