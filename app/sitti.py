"""Sitti, the tutor mascot: greets you when the app opens (today's topics and plan) and asks
for your goals for next session when you end a session (the blue button in the top bar).

Both are Streamlit dialogs. Streamlit requires a dialog title: a blank one, so only Sitti speaks.
What the student writes is shown on Home. The goals for next session from the last "Wrap up" are also kept in the browser
(localStorage, assets/review_store.js; never in the shared database), so the welcome window of the
next visit shows it. Call review_store() once per run, at the end (app/main.py)."""

import base64
from datetime import date
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from sitt.profile_store import get_profile
from sitt.progress import task_position
from sitt.ui.student import all_tasks, check_questions, today
from sitt.units import get_unit, load_units

ss = st.session_state

# As an <img> with a data URL: st.html filters an inline <svg> out of the page.
SITTI = ("data:image/svg+xml;base64,"
         + base64.b64encode((Path(__file__).parent / "assets" / "sitti.svg").read_bytes()).decode())

STYLE = """<style>
  .sitti-hello {display: flex; align-items: center; gap: 1.1rem; margin-bottom: .4rem;}
  .sitti-hello img {width: 130px; height: auto; flex-shrink: 0;}
  .sitti-bubble {position: relative; flex: 1; border: 3px solid #1d34ad; border-radius: 18px;
                 padding: .9rem 1.1rem; background: #fff;}
  .sitti-bubble::before {content: ""; position: absolute; left: -14px; top: 38%; width: 22px; height: 22px;
                         background: #fff; border-left: 3px solid #1d34ad; border-bottom: 3px solid #1d34ad;
                         transform: rotate(45deg);}
  .sitti-bubble b {display: block; color: #12206b; font-size: 1.15rem; line-height: 1.35;}
  .stDialog [data-testid="InputInstructions"] {display: none;}
  @media (max-width: 520px) { .sitti-hello img {width: 80px;} }
</style>"""


MAX_REVIEW = 2000    # characters per field kept in the browser


@lru_cache(maxsize=None)
def _review_component():
    js = (Path(__file__).parent / "assets" / "review_store.js").read_text(encoding="utf-8")
    return st.components.v2.component("sitt_review_store", js=js, css="", isolate_styles=True)


def review_store():
    """Render the (invisible) store: save the review written in this visit, and receive the one
    from the last visit once. When it arrives, the page is drawn again so the welcome window shows it."""
    result = _review_component()(key="sitt_review_store", data={"save": ss.get("review_to_save")},
                                 on_review_change=lambda: None)
    raw = getattr(result, "review", None) if result is not None else None
    if raw is not None and "last_review" not in ss:
        clean = {k: str(raw.get(k) or "").strip()[:MAX_REVIEW] for k in ("next", "day")} \
            if isinstance(raw, dict) else {}
        ss["last_review"] = clean if clean.get("next") else {}
        if ss["last_review"] and not ss.get("plan_asked"):
            st.rerun()


def last_review_box(review):
    """The goals for next session the student wrote in "Wrap up" last time, for the welcome window."""
    when = review.get("day", "")
    try:
        when = date.fromisoformat(when).strftime("%-d %B")
    except ValueError:
        pass
    st.html('<div class="small" style="padding:.7rem .9rem;background:#e6eaf6;border-radius:10px;'
            'margin-bottom:.4rem">'
            f'<div class="muted small">Last session{" · " + escape(when) if when else ""}</div>'
            + (f'<div style="white-space:pre-line;margin-top:.2rem"><b>Your goals for this session:</b> '
               f'{escape(review["next"])}</div>' if review.get("next") else '')
            + '</div>')


def sitti_says(text):
    """Sitti on the left, a speech bubble with `text` (plain text) on the right."""
    st.html(f'{STYLE}<div class="sitti-hello"><img src="{SITTI}" alt="Sitti">'
            f'<div class="sitti-bubble"><b>{escape(text)}</b></div></div>')


@st.dialog(" ", width="medium", dismissible=False)
def todays_plan():
    """Asked when the app is opened: today's topics and plan, which Home shows afterwards."""
    last = ss.get("last_review")
    if last:
        sitti_says("Hi, I'm Sitti! Welcome back. These were your goals for today. "
                   "What do you want to learn today?")
        last_review_box(last)
    else:
        sitti_says("Hi, I'm Sitti! Nice to see you. What do you want to learn today?")
    st.markdown("#### Today's topics")
    st.pills("Topics", [f"{u.id} · {u.name}" for u in load_units()], selection_mode="multi",
             key="plan_goal_in", label_visibility="collapsed")
    st.markdown("#### What is your plan?")
    st.text_area("What is your plan?", key="plan_how_in", height=130, label_visibility="collapsed",
                 placeholder="e.g. read the theory first, then solve three tasks without a hint")
    go, skip = st.columns(2)
    if go.button("Continue", type="primary", width="stretch"):
        ss["plan_goal"] = ", ".join(ss.get("plan_goal_in") or [])
        ss["plan_how"] = ss.get("plan_how_in", "").strip()
        ss["plan_asked"] = True
        st.rerun()
    if skip.button("Skip", width="stretch"):
        ss["plan_asked"] = True
        st.rerun()


def welcome():
    """Call on every run: the window stays until Continue or Skip. The app reruns by itself right
    after it opens (e.g. when the browser store loads), and a dialog that is not called again closes."""
    if not ss.get("plan_asked"):
        todays_plan()


def today_summary():
    """A short list of today's work, folded away: topics, solved tasks, check-yourself questions."""
    day = today().isoformat()
    events = [e for e in get_profile().events if e.day == day]
    tasks = {t.id: t for t in all_tasks()}
    solved = [tasks[e.item] for e in events if e.kind in ("solved", "practice") and e.item in tasks]
    solved = list({t.id: t for t in solved}.values())                       # each task once
    questions = {q["id"]: q for q in check_questions()}
    checks = [questions[e.item] for e in events if e.kind == "check" and e.item in questions]
    units = sorted({task_position(t, all_tasks())[0].id for t in solved} | {q["unit"] for q in checks})

    with st.expander(f"Today's summary · {len(solved)} task{'s' if len(solved) != 1 else ''} solved"):
        if not units:
            st.markdown("Nothing solved yet today.")
            return
        lines = ["**Topics**"] + [f"- {u} · {get_unit(u).name}" for u in units]
        if solved:
            lines += ["", "**Tasks solved**"]
            for t in solved:
                unit, pos, count = task_position(t, all_tasks())
                text = t.text if len(t.text) <= 60 else t.text[:60] + "…"
                lines.append(f"- Unit {unit.id} · Task {pos} of {count}: {text}")
        if checks:
            lines += ["", f"**Check-yourself questions answered:** {len(checks)}"]
        st.markdown("\n".join(lines))


@st.dialog(" ", width="medium")
def session_review():
    """The blue button in the top bar: what are your goals for next session."""
    sitti_says("Well done today! What are your goals for next session?")
    today_summary()
    st.markdown("#### Your goals for next session")
    st.text_area("Your goals for next session", key="review_next_in", value=ss.get("review_next", ""),
                 height=110, label_visibility="collapsed",
                 placeholder="e.g. solve the GROUP BY tasks without a hint")
    if st.button("Save", type="primary", width="stretch"):
        ss["review_next"] = ss.get("review_next_in", "").strip()
        # only the goals are kept in the browser: the welcome window of the next visit shows them
        ss["review_to_save"] = {"next": ss["review_next"][:MAX_REVIEW], "day": date.today().isoformat()}
        st.rerun()
