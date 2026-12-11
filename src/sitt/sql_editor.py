"""The query editor with marks under the wrong parts of the student's query.

    from sitt.sql_editor import sql_editor
    sql = sql_editor(key="editor_P3_0", value=saved_sql, marks=[(70, 91, "①")], marked_text=checked_sql)

Streamlit's st.text_area can only show plain text, so this is a small custom component
(components/sql_editor.js): a textarea over a backdrop with the same text, where the wrong parts
have a colored background. The marks are only shown while the text is still the checked query.

A new `key` creates a new, empty editor showing `value`; use one key per task (and a new one after
"Reset this task"). The text reaches Python when the editor loses focus or on Ctrl/Cmd+Enter.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import streamlit as st

_COMPONENT_DIR = Path(__file__).parent / "components"


@lru_cache(maxsize=None)
def _component():
    js = (_COMPONENT_DIR / "sql_editor.js").read_text(encoding="utf-8")
    css = (_COMPONENT_DIR / "sql_editor.css").read_text(encoding="utf-8")
    return st.components.v2.component("sitt_sql_editor", js=js, css=css)


def js_index(text: str, index: int) -> int:
    """Python string index -> JavaScript (UTF-16) index; they differ after emoji and similar characters."""
    return len(text[:index].encode("utf-16-le")) // 2


def sql_editor(key: str, value: str = "", marks: list[tuple[int, int, str]] | None = None,
               marked_text: str = "", missing: bool = False, placeholder: str = "SELECT ...",
               height: int = 170, label: bool = True) -> str:
    """Show the editor and return its current text.

    marks:       [(start, end, symbol)] as Python indices into marked_text
    missing:     the diagnosis also found something missing (no mark possible); adds a note
    label:       show "Your query" above the editor (off where the page has its own heading)
    """
    data = {
        "value": value,
        "marks": [[js_index(marked_text, s), js_index(marked_text, e), sym] for s, e, sym in (marks or [])],
        "marked_text": marked_text.replace("\r\n", "\n"),
        "missing": bool(missing),
        "placeholder": placeholder,
        "height": int(height),
        "label": bool(label),
    }
    result = _component()(key=key, data=data, on_value_change=lambda: None)
    text = getattr(result, "value", None) if result is not None else None
    return value if text is None else str(text)
