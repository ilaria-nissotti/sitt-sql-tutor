"""Colours, cards and small HTML pieces following the design PDF."""

from __future__ import annotations

import html

import streamlit as st

CSS = """
<style>
:root { --sitt-blue: #0b2fa0; --sitt-blue-soft: #e8ecf8; --sitt-ink: #11151c; --sitt-muted: #6b7280;
        --sitt-warn: #9a4b00; --sitt-ok: #0f7b3f; --sitt-line: #e5e7eb; --sitt-flame: #fdf0e1; }
.stApp { background: #f4f5f7; }
.block-container { padding-top: 3.6rem; max-width: 1400px; }   /* room for the top navigation */

/* top bar */
.sitt-bar { display:flex; align-items:center; gap:.6rem; margin-bottom:.8rem; flex-wrap:wrap; }
.sitt-logo { background:var(--sitt-blue); color:#fff; border-radius:8px; width:34px; height:34px;
             display:flex; align-items:center; justify-content:center; font-size:18px; }
.sitt-name { color:var(--sitt-blue); font-weight:700; font-size:1.3rem; }
.sitt-pill { background:var(--sitt-blue-soft); color:var(--sitt-blue); border-radius:999px;
             padding:.25rem .8rem; font-size:.85rem; font-weight:600; }
.sitt-pill-flame { background:var(--sitt-flame); color:var(--sitt-warn); }
.sitt-pills { margin-left:auto; display:flex; gap:.5rem; }

/* cards = Streamlit containers with border=True */
[data-testid="stVerticalBlockBorderWrapper"] { background:#fff; border-radius:12px; }

.sitt-kicker { color:var(--sitt-muted); font-size:.75rem; font-weight:600; letter-spacing:.06em;
               text-transform:uppercase; margin:0; }
.sitt-title { font-size:1.9rem; font-weight:700; margin:.1rem 0 .4rem 0; color:var(--sitt-ink); }
.sitt-muted { color:var(--sitt-muted); font-size:.9rem; }

/* schema tables */
.sitt-table { border:1px solid var(--sitt-line); border-radius:8px; margin-bottom:.6rem; overflow:hidden; }
.sitt-table-name { background:#f1f2f4; padding:.35rem .7rem; font-family:monospace; font-weight:600; }
.sitt-cols { padding:.35rem .7rem; font-family:monospace; font-size:.85rem; line-height:1.6; }
.sitt-key { text-decoration:underline; }
.sitt-tag { color:var(--sitt-muted); font-size:.75rem; }

/* tutor bubbles */
.sitt-bubble { background:#f1f2f4; border-radius:10px; padding:.7rem .9rem; margin-bottom:.6rem; font-size:.95rem; }
.sitt-bubble-label { color:var(--sitt-muted); font-size:.72rem; font-weight:700; letter-spacing:.05em;
                     text-transform:uppercase; margin-bottom:.25rem; }
.sitt-bubble-xp { background:#e9f6ee; }
.sitt-leak { color:var(--sitt-warn); font-size:.78rem; margin-top:.35rem; }
.sitt-count-warn { color:var(--sitt-warn); font-weight:600; }
.sitt-count-ok { color:var(--sitt-ok); font-weight:600; }
.sitt-levels { font-size:.85rem; line-height:1.7; margin:.2rem 0 .4rem 0; }
.sitt-level-used { color:var(--sitt-blue); }
.sitt-level-open { color:var(--sitt-muted); }

/* expected result on the task card */
.sitt-expect { background:#f6f7fb; border-left:3px solid var(--sitt-blue); border-radius:6px;
               padding:.5rem .7rem; margin:.4rem 0 .6rem 0; font-size:.9rem; }
.sitt-expect-table { border-collapse:collapse; margin:.4rem 0; font-family:ui-monospace, Consolas, monospace;
                     font-size:.74rem; width:100%; table-layout:fixed; }
.sitt-expect-table th, .sitt-expect-table td { border:1px solid #e1e4ea; padding:.15rem .35rem; text-align:left;
                                                 overflow-wrap:anywhere; vertical-align:top; }
.sitt-expect-table th { background:#eceff6; }
.sitt-more { color:var(--sitt-muted); font-style:italic; }

/* progress dashes ("Task 3 of 8") and bars */
.sitt-dashes { display:flex; gap:4px; margin:.1rem 0 .6rem 0; }
.sitt-dash { width:28px; height:5px; border-radius:3px; background:#d9dce3; }
.sitt-dash-done { background:var(--sitt-blue); }
.sitt-dash-now { background:#8ea2e0; }
.sitt-bar-track { background:#e5e7eb; border-radius:999px; height:7px; overflow:hidden; margin:.4rem 0; }
.sitt-bar-fill { background:var(--sitt-blue); height:100%; border-radius:999px; }

/* hero card on Home (a Streamlit container with key="sitt_hero") */
.st-key-sitt_hero { background:var(--sitt-ink); border-radius:14px; padding:1.4rem 1.6rem 1.5rem 1.6rem; }
.st-key-sitt_hero .sitt-kicker { color:#c9cdd6; }
.st-key-sitt_hero h2 { color:#fff; margin:.2rem 0 .3rem 0; font-size:1.8rem; padding:0; }
.st-key-sitt_hero p { color:#e5e7eb; margin:0 0 .4rem 0; }
.st-key-sitt_hero button { background:#fff; border:none; }
.st-key-sitt_hero button p { color:var(--sitt-ink) !important; font-weight:600; margin:0; }

/* week dots */
.sitt-week { display:flex; gap:.3rem; margin:.4rem 0 .5rem 0; justify-content:space-between; }
.sitt-day { display:flex; flex-direction:column; align-items:center; gap:.2rem; font-size:.72rem; color:var(--sitt-muted); }
.sitt-dot { width:20px; height:20px; border-radius:50%; border:2px solid #d1d5db; }
.sitt-dot-done { background:var(--sitt-blue); border-color:var(--sitt-blue); }
.sitt-dot-today { border-color:var(--sitt-blue); }

/* unit cards and chips */
.sitt-unit-head { display:flex; justify-content:space-between; align-items:center; gap:.4rem; }
.sitt-unit-no { color:var(--sitt-muted); font-size:.72rem; font-weight:600; letter-spacing:.05em; }
.sitt-unit-name { font-weight:700; font-size:1.02rem; margin:.25rem 0 .1rem 0; color:var(--sitt-ink); min-height:2.6em; }
.sitt-ustatus { font-size:.7rem; font-weight:700; border-radius:999px; padding:.1rem .55rem; white-space:nowrap; }
.sitt-ustatus-mastered { background:var(--sitt-blue); color:#fff; }
.sitt-ustatus-progress { border:1.5px solid var(--sitt-blue); color:var(--sitt-blue); }
.sitt-ustatus-open { color:var(--sitt-muted); }
.sitt-map { display:grid; grid-template-columns:repeat(auto-fit, minmax(92px, 1fr)); gap:.4rem; }
.sitt-chip { border:1.5px solid #cfd4dc; border-radius:8px; padding:.4rem .5rem; font-size:.74rem; min-height:58px; }
.sitt-chip b { display:block; font-size:.7rem; }
.sitt-chip-mastered { background:var(--sitt-blue); color:#fff; border-color:var(--sitt-blue); }
.sitt-chip-here { background:var(--sitt-blue-soft); border-color:var(--sitt-blue); color:var(--sitt-blue); }
.sitt-chip-topic { border-style:dashed; border-color:var(--sitt-warn); background:var(--sitt-flame); color:var(--sitt-warn); }

/* Game page */
.sitt-tile { display:flex; gap:.8rem; align-items:center; }
.sitt-tile-icon { width:44px; height:44px; border-radius:10px; background:var(--sitt-blue-soft); display:flex;
                  align-items:center; justify-content:center; font-size:1.3rem; }
.sitt-tile-flame { background:var(--sitt-flame); }
.sitt-tile-label { color:var(--sitt-muted); font-size:.8rem; }
.sitt-tile-value { font-size:1.6rem; font-weight:700; line-height:1.15; color:var(--sitt-ink); }
.sitt-badge { display:flex; gap:.7rem; align-items:center; border:1px solid var(--sitt-line); border-radius:10px;
              padding:.6rem .7rem; height:100%; }
.sitt-badge-icon { width:40px; height:40px; border-radius:9px; display:flex; align-items:center; justify-content:center;
                   font-size:1.2rem; background:var(--sitt-blue); }
.sitt-badge-open .sitt-badge-icon { background:#fff; border:2px dashed #b5bac4; filter:grayscale(1); opacity:.6; }
.sitt-badge-name { font-weight:700; font-size:.92rem; }
.sitt-badge-note { color:var(--sitt-muted); font-size:.78rem; }
.sitt-board-row { display:flex; justify-content:space-between; padding:.45rem .6rem; border-radius:8px; }
.sitt-board-you { background:var(--sitt-blue-soft); font-weight:700; }
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def esc(text) -> str:
    return html.escape(str(text))


def top_bar(right_html: str = "") -> None:
    """Logo + name on the left, pills (streak, XP, mode) on the right."""
    st.markdown(f'<div class="sitt-bar"><div class="sitt-logo">🗄</div><div class="sitt-name">SITT</div>'
                f'<div class="sitt-pills">{right_html}</div></div>', unsafe_allow_html=True)


def pill(text: str, flame: bool = False) -> str:
    return f'<span class="sitt-pill{" sitt-pill-flame" if flame else ""}">{esc(text)}</span>'


def progress_bar(fraction: float) -> str:
    pct = max(0.0, min(1.0, fraction)) * 100
    return f'<div class="sitt-bar-track"><div class="sitt-bar-fill" style="width:{pct:.0f}%"></div></div>'


def status_badge(status: str) -> str:
    css = {"Mastered": "mastered", "In progress": "progress"}.get(status, "open")
    return f'<span class="sitt-ustatus sitt-ustatus-{css}">{esc(status)}</span>'
