"""Slide check: try the lecture-slide matching and verify that the slides stay local.

    streamlit run scripts/slides_check.py

1. Click "Upload slides" in the sidebar and choose your lecture PDFs. They are read in your browser.
2. "What the server received" shows the complete message Python got: only numbers
   and concept ids. Use the browser's network tab to confirm no PDF is uploaded
   (instructions on the page).
3. Check whether the slide found for each concept is right, and which tasks SITT
   would offer for each lecture.
"""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from sitt.concepts import get_concept, load_concepts  # noqa: E402
from sitt.slide_picker import open_slide, slide_map_error, slide_picker  # noqa: E402
from sitt.slides import format_slides  # noqa: E402
from sitt.tasks import load_tasks  # noqa: E402

st.set_page_config(page_title="SITT slide check", layout="wide")

with st.sidebar:
    st.header("My lecture slides")
    st.caption("One PDF per lecture. They are sorted by file name; use the arrows to fix the order.")
    slide_map = slide_picker()
    if slide_map_error():
        st.error(f"The browser sent something unexpected and it was rejected: {slide_map_error()}")

st.title("Slide check")
st.write("Try how SITT matches your lecture slides to SQL concepts, and check that the slides stay on "
         "your computer.")

with st.expander("How to check that no slide content is uploaded", expanded=slide_map is None):
    st.markdown("""
1. Open the browser's developer tools (**F12**, or right-click → *Inspect*) and choose the **Network** tab.
2. Tick **Preserve log**, then click "Upload slides" in the sidebar.
3. Look through the requests. You should see:
   - requests to `cdn.jsdelivr.net` that **download** the PDF reader (`pdf.min.mjs`, `pdf.worker.min.mjs`),
   - Streamlit's own connection (`_stcore/stream`, a WebSocket). Its messages carry the slide map shown below:
     numbers and concept ids only.
   - **No** request that sends a PDF file, and no slide text in any message.
4. Optional: in the WebSocket's *Messages* tab, search for a word that appears on one of your slides.
   It should not be found.
""")

if slide_map is None:
    st.info("No slides opened yet. Click 'Upload slides' in the sidebar and choose your lecture PDFs, "
            "a ZIP of them, or the folder they are in.")
    st.stop()

tasks = load_tasks()

st.subheader("Overview")
cols = st.columns(4)
cols[0].metric("Lectures", slide_map.lectures)
cols[1].metric("Slides", slide_map.total_slides)
cols[2].metric("Concepts found", f"{len(slide_map.concepts_found())} / {len(load_concepts())}")
cols[3].metric("Tasks that fit", sum(1 for t in tasks if slide_map.task_lecture(t)))

st.subheader("Where each concept is introduced")
st.caption("Check these against your slides: this is where hint links will point. Click a row's button to "
           "open the slide large (drawn in your browser).")
rows = []
for c in load_concepts():
    place = slide_map.intro(c.id)
    rows.append({"concept": c.name, "id": c.id, "place": place})
found = [r for r in rows if r["place"]]
for r in found:
    left, mid, right = st.columns([5, 3, 2])
    left.write(r["concept"])
    mid.write(f"Lecture {r['place'][0]}, slide {r['place'][1]}")
    if right.button("🔍 Open slide", key=f"show_{r['id']}"):
        open_slide(*r["place"])
        st.rerun()
missing = [r["concept"] for r in rows if not r["place"]]
if missing:
    st.caption("Not found in your slides: " + ", ".join(missing))

st.subheader("Practice tasks per lecture")
for lecture in range(1, slide_map.lectures + 1):
    introduced = slide_map.introduced_in(lecture)
    lecture_tasks = slide_map.tasks_for_lecture(tasks, lecture)
    title = f"Lecture {lecture}: {len(lecture_tasks)} task(s)"
    with st.expander(title):
        names = ", ".join(get_concept(c).name for c in introduced) or "no new concepts found"
        st.write(f"**Introduces:** {names}")
        if lecture_tasks:
            st.dataframe(pd.DataFrame([{
                "task": t.id,
                "difficulty": t.difficulty,
                "based on": format_slides(slide_map.task_slides(t, lecture)),
                "concepts": ", ".join(t.concepts),
                "text": t.text,
            } for t in lecture_tasks]), hide_index=True, width="stretch")

st.subheader("What the server received")
st.caption("This is everything Python got from your browser about your slides: per lecture the number of "
           "slides, and per slide the concepts found (lecture, slide, concept id, score, found in title).")
st.json({
    "lectures (slides per lecture)": list(slide_map.slide_counts),
    "hits": [list(asdict(h).values()) for h in slide_map.hits],
}, expanded=False)
