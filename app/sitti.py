"""Sitti, the tutor mascot: greets you when the app opens (today's topics and plan) and asks
for your goals for next session when you end a session (the blue button in the top bar).

Both are Streamlit dialogs. Streamlit requires a dialog title: a blank one, so only Sitti speaks.
What the student writes is shown on Home. The topics and goals for next session from the last
"Wrap up" are also kept in the browser (localStorage, assets/review_store.js; never in the shared
database): the welcome window of the next visit shows the goals and has those topics already
selected, marked "last time". Call review_store() once per run, at the end (app/main.py)."""

import base64
import re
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
  /* The dialog title is blank, so Sitti's speech bubble moves up over the close button (×) and
     catches its clicks: keep the button on top. */
  [role="dialog"] button[aria-label="Close"] {z-index: 10; top: 12px; right: 12px;}
  @media (max-width: 520px) { .sitti-hello img {width: 80px;} }
</style>"""


MAX_REVIEW = 2000    # characters per field kept in the browser


def unit_label(unit_id, pinned=()):
    """'3 · NULL values'; a topic planned in the last "Wrap up" ends in '· last time'."""
    name = next(u.name for u in load_units() if u.id == unit_id)
    return f"{unit_id} · {name}{' · last time' if unit_id in pinned else ''}"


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
        raw = raw if isinstance(raw, dict) else {}
        clean = {k: str(raw.get(k) or "").strip()[:MAX_REVIEW] for k in ("next", "day")}
        ids = {u.id for u in load_units()}
        topics = raw.get("topics") if isinstance(raw.get("topics"), list) else []
        clean["topics"] = sorted({t for t in topics if isinstance(t, int) and t in ids})
        ss["last_review"] = clean if clean["next"] or clean["topics"] else {}
        if ss["last_review"] and not ss.get("plan_asked"):
            st.rerun()


def last_review_box(review):
    """The goals for next session the student wrote in "Wrap up" last time, for the welcome window."""
    when = review.get("day", "")
    try:
        when = date.fromisoformat(when).strftime("%-d %B")
    except ValueError:
        pass
    if review.get("next"):
        st.html('<div class="small" style="padding:.7rem .9rem;border:1.5px solid #f5c542;background:#fffaf0;'
                'border-radius:10px;margin-bottom:.4rem">'
                f'<div class="muted small">Your goals from last time{" · " + escape(when) if when else ""}</div>'
                f'<div style="white-space:pre-line;margin-top:.2rem">{escape(review["next"])}</div></div>')


def sitti_says(text):
    """Sitti on the left, a speech bubble with `text` (plain text) on the right."""
    st.html(f'{STYLE}<div class="sitti-hello"><img src="{SITTI}" alt="Sitti">'
            f'<div class="sitti-bubble"><b>{escape(text)}</b></div></div>')


def topic_pills(key, pinned=()):
    """All topics to choose from (several). Topics in `pinned` say "last time" and get a yellow frame."""
    css = "".join(f'.st-key-{key} button:nth-of-type({i + 1}) {{box-shadow: 0 0 0 2px #f5c542;}}'
                  for i, u in enumerate(load_units()) if u.id in pinned)
    if css:
        st.html(f"<style>{css}</style>")
    st.pills("Topics", [u.id for u in load_units()], selection_mode="multi", key=key,
             format_func=lambda i: unit_label(i, pinned), label_visibility="collapsed")


@st.dialog(" ", width="medium", dismissible=False)
def todays_plan():
    """Asked when the app is opened: today's topics and plan, which Home shows afterwards."""
    last = ss.get("last_review") or {}
    pinned = last.get("topics", [])
    sitti_says("Hi, I'm Sitti! What do you want to learn today?")
    last_review_box(last)
    if pinned and not ss.get("_plan_preselected"):     # once, before the topic buttons are drawn
        ss["plan_goal_in"], ss["_plan_preselected"] = list(pinned), True
    st.markdown("#### Today's topics")
    topic_pills("plan_goal_in", pinned)
    st.markdown("#### What is your plan?")
    st.text_area("What is your plan?", key="plan_how_in", height=130, label_visibility="collapsed",
                 placeholder="One step per line, e.g.\nread the theory on JOINs\nsolve three tasks without a hint")
    go, skip = st.columns(2)
    if go.button("Continue", type="primary", width="stretch"):
        ss["plan_topics"] = sorted(ss.get("plan_goal_in") or [])
        ss["plan_goal"] = ", ".join(unit_label(i) for i in ss["plan_topics"])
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
    sitti_says("Well done today! What's next?")
    today_summary()
    st.markdown("#### Topics for next session")
    if "review_topics_in" not in ss:
        ss["review_topics_in"] = list(ss.get("review_topics", []))
    topic_pills("review_topics_in")
    st.markdown("#### Your goals for next session")
    st.text_area("Your goals for next session", key="review_next_in", value=ss.get("review_next", ""),
                 height=110, label_visibility="collapsed",
                 placeholder="One goal per line, e.g.\nsolve the GROUP BY tasks without a hint\nunderstand HAVING")
    save, close = st.columns(2)
    if close.button("Close", key="review_close", width="stretch"):
        st.rerun()
    if save.button("Save", type="primary", width="stretch"):
        ss["review_next"] = ss.get("review_next_in", "").strip()
        ss["review_topics"] = sorted(ss.get("review_topics_in") or [])
        # kept in the browser: the welcome window of the next visit shows them
        ss["review_to_save"] = {"next": ss["review_next"][:MAX_REVIEW], "topics": ss["review_topics"],
                                "day": today().isoformat()}
        st.rerun()


# --------------------------------------------------------------------------- #
# My goals: a checklist of today's goals (the "My goals" button in the top bar)
# --------------------------------------------------------------------------- #

def split_goals(text):
    """Free text -> separate goals, by fixed rules (no LLM): one per line, or separated by ";" or
    ", then". Bullets and numbers at the start are removed. 'read the theory, then solve 3 tasks'
    gives two goals."""
    parts = re.split(r"\n|;|,\s*then\s+", text or "")
    goals = []
    for part in parts:
        part = re.sub(r"^\s*(?:[-*•–]|\d+[.)])\s*", "", part).strip(" .,")
        if part and part.lower() not in (g.lower() for g in goals):
            goals.append(part[0].upper() + part[1:])
    return goals


def todays_goals():
    """Today's topics (welcome window), the goals from last session and today's plan, each once."""
    goals = [f"Work on {unit_label(i)}" for i in ss.get("plan_topics", [])]
    for text in ((ss.get("last_review") or {}).get("next", ""), ss.get("plan_how", "")):
        goals += [g for g in split_goals(text) if g.lower() not in (x.lower() for x in goals)]
    return goals


@st.dialog(" ", width="medium")
def my_goals():
    """Tick off today's goals. What is ticked is kept for this visit."""
    goals = todays_goals()
    done = ss.setdefault("goals_done", set())
    st.html(STYLE)
    st.markdown("#### My goals for today")
    if not goals:
        st.markdown("No goals yet. Choose topics and write a plan in the welcome window, "
                    "or set goals for next time in **Wrap up**.")
    for n, goal in enumerate(goals):
        def toggle(goal=goal, key=f"goal_{n}"):
            (done.add if ss[key] else done.discard)(goal)
        st.checkbox(goal, value=goal in done, key=f"goal_{n}", on_change=toggle)
    count = sum(g in done for g in goals)
    if goals:
        st.progress(count / len(goals), text=f"{count} of {len(goals)} done")
    if goals and count == len(goals):
        st.success("All goals reached. Well done!")
    if st.button("Close", key="goals_close", width="stretch"):
        st.rerun()
