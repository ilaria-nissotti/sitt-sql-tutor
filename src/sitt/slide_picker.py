"""The "My lecture slides" component for Streamlit pages.

    from sitt.slide_picker import open_slide, slide_picker
    slide_map = slide_picker()                 # None until the student has opened slides
    open_slide(3, 12); st.rerun()              # shows lecture 3, slide 12 in a large viewer

The PDFs are opened and read by JavaScript in the student's browser
(components/slide_picker.js). Python only receives lecture/slide numbers and
concept ids, and every value is checked by sitt.slides.validate() before use.
Never replace this with st.file_uploader: that would send the files to the server.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import streamlit as st

from sitt.concepts import load_concepts
from sitt.slides import SlideMap, SlideMapError, validate

_COMPONENT_DIR = Path(__file__).parent / "components"
_STATE = "_sitt_slide_map"
_ERROR = "_sitt_slide_error"


@lru_cache(maxsize=None)
def _component():
    """Register the component once per server process."""
    js = "\n".join((_COMPONENT_DIR / name).read_text(encoding="utf-8")
                   for name in ("slide_matcher.js", "slide_picker.js"))
    css = (_COMPONENT_DIR / "slide_picker.css").read_text(encoding="utf-8")
    return st.components.v2.component("sitt_slide_picker", js=js, css=css)


@lru_cache(maxsize=None)
def _concepts_for_browser() -> tuple[dict, ...]:
    """What the browser needs to match slides: ids and patterns (no cards, no names)."""
    return tuple({"id": c.id, "slide": list(c.slide), "title": list(c.title)} for c in load_concepts())


@lru_cache(maxsize=None)
def rules_id() -> str:
    """Short id of the matching rules; the browser's results must carry it (see sitt.slides.validate)."""
    raw = json.dumps(_concepts_for_browser(), sort_keys=True) + _matcher_source()
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


@lru_cache(maxsize=None)
def _matcher_source() -> str:
    return (_COMPONENT_DIR / "slide_matcher.js").read_text(encoding="utf-8")


def open_slide(lecture: int, slide: int) -> None:
    """Ask the component to open a slide in the large viewer (on the next run). Call st.rerun() after."""
    n = (st.session_state.get("_sitt_show") or (0, 0, 0))[2] + 1   # new number = new request
    st.session_state["_sitt_show"] = (int(lecture), int(slide), n)


def slide_picker(key: str = "sitt_slides") -> SlideMap | None:
    """Show the component; return the student's slide map, or None if no slides are open.

    Slides requested with open_slide() are shown in a large viewer over the page.
    """
    current = st.session_state.get(_STATE)
    show = st.session_state.get("_sitt_show")
    data = {
        "concepts": list(_concepts_for_browser()),
        "rules": rules_id(),
        "show": list(show) if show else None,
        "have": isinstance(current, SlideMap),
    }
    result = _component()(key=key, data=data, on_slide_map_change=lambda: None)

    payload = getattr(result, "slide_map", None) if result is not None else None
    if payload is not None:
        try:
            current = validate(payload, rules=rules_id())
            st.session_state[_ERROR] = None
        except SlideMapError as e:
            current = None
            st.session_state[_ERROR] = str(e)
        st.session_state[_STATE] = current

    return current if isinstance(current, SlideMap) and not current.is_empty else None


def slide_map_error() -> str | None:
    """Why the last message from the browser was rejected, if it was."""
    return st.session_state.get(_ERROR)
