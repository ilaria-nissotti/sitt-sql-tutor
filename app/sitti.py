"""Sitti, the tutor mascot: greets you when the app opens (today's topics and plan) and asks
what you learned when you end a session (the blue button in the top bar).

Both are Streamlit dialogs. Streamlit requires a dialog title: a blank one, so only Sitti speaks.
What the student writes stays in the session (st.session_state) and is shown on Home."""

import base64
from html import escape
from pathlib import Path

import streamlit as st

from sitt.units import load_units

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


def sitti_says(text):
    """Sitti on the left, a speech bubble with `text` (plain text) on the right."""
    st.html(f'{STYLE}<div class="sitti-hello"><img src="{SITTI}" alt="Sitti">'
            f'<div class="sitti-bubble"><b>{escape(text)}</b></div></div>')


@st.dialog(" ", width="medium", dismissible=False)
def todays_plan():
    """Asked when the app is opened: today's topics and plan, which Home shows afterwards."""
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


@st.dialog(" ", width="medium")
def session_review():
    """The blue button in the top bar: what did you learn, what are your goals for next session."""
    sitti_says("Well done today! Tell me what you learned, and what your goals are for next session.")
    st.markdown("#### What did you learn today?")
    st.text_area("What did you learn today?", key="review_learned_in", value=ss.get("review_learned", ""),
                 height=130, label_visibility="collapsed",
                 placeholder="e.g. how a JOIN combines two tables, and why I need the ON condition")
    st.markdown("#### Your goals for next session")
    st.text_area("Your goals for next session", key="review_next_in", value=ss.get("review_next", ""),
                 height=110, label_visibility="collapsed",
                 placeholder="e.g. solve the GROUP BY tasks without a hint")
    if st.button("Save", type="primary", width="stretch"):
        ss["review_learned"] = ss.get("review_learned_in", "").strip()
        ss["review_next"] = ss.get("review_next_in", "").strip()
        st.rerun()
