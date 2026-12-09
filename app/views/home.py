"""Home: continue where you stopped, this week, and the learning path (design page 1).

Everything is computed from the student's progress events (sitt.progress.summarize)."""

import streamlit as st

import ui
from sitt import shared_store
from sitt.profile_store import get_profile, on_leaderboard
from sitt.progress import task_position
from sitt.ui.student import all_tasks, leaderboard, slide_map, summary
from sitt.units import format_range, slide_range

s = summary()
tasks = all_tasks()
slides = slide_map()


def board_note():
    """One line about the weekly leaderboard (the full board is on the Game page)."""
    if not shared_store.enabled():
        return "Leaderboard: coming with the shared database (opt-in, nicknames only)."
    entries = leaderboard()
    if entries is None:
        return "Leaderboard: can't be loaded right now."
    if not (on_leaderboard() and get_profile().nickname):
        return f"Leaderboard: {len(entries)} on it this week. Join it on the Game page (opt-in, nicknames only)."
    mine = next((e for e in entries if e.profile_id == get_profile().id), None)
    if mine is None:
        return "Leaderboard: you appear once you earn XP this week."
    return f"Leaderboard: you are #{mine.rank} of {len(entries)} this week."


goal, plan = st.session_state.get("plan_goal"), st.session_state.get("plan_how")
if goal or plan:                        # what the student wrote in the welcome window
    st.html('<div class="small" style="padding:.6rem .9rem;background:#e6eaf6;border-radius:10px;'
            'margin-bottom:.6rem">'
            + (f'<b>Today I want to learn:</b> {ui.h(goal)}' if goal else '')
            + (f'<div style="white-space:pre-line;margin-top:.2rem"><b>My plan:</b> {ui.h(plan)}</div>' if plan else '')
            + '</div>')

learned, nxt = st.session_state.get("review_learned"), st.session_state.get("review_next")
if learned or nxt:                      # what the student wrote in "Wrap up" (top bar)
    st.html('<div class="small" style="padding:.6rem .9rem;background:#e6eaf6;border-radius:10px;'
            'margin-bottom:.6rem">'
            + (f'<div style="white-space:pre-line"><b>What I learned today:</b> {ui.h(learned)}</div>' if learned else '')
            + (f'<div style="white-space:pre-line;margin-top:.2rem"><b>My goals for next session:</b> '
               f'{ui.h(nxt)}</div>' if nxt else '')
            + '</div>')

hero, week = st.columns([2.6, 1.2], gap="medium")
with hero:
    unit = s.continue_unit
    up = next(u for u in s.units if u.unit.id == unit.id)
    if s.next_task is not None:
        _, pos, count = task_position(s.next_task, tasks)
        detail = f"Task {pos} of {count}."
        if up.no_hint:
            detail += f" You have solved {up.no_hint} task{'s' if up.no_hint != 1 else ''} in this unit without a hint."
    else:
        detail = "You have solved every task of this unit."
    eyebrow = "Continue where you stopped" if up.solved else "Start here"
    st.html(f'<div class="hero"><div class="eyebrow" style="color:#c7cbd4">{eyebrow}</div>'
            f'<h2>Unit {unit.id} · {ui.h(unit.name)}</h2>'
            f'<div style="color:#d1d5db">{ui.h(detail)}</div></div>')
    label = "Continue task" if s.next_task is not None else "Practise this unit again"
    if st.button(label, type="primary"):
        ui.open_practice(unit.id, s.next_task.id if s.next_task is not None else None)

with week:
    with st.container(key="card_week"):
        days = "".join(
            f'<div style="text-align:center;font-size:.72rem;color:#6b7280">'
            f'<div style="width:22px;height:22px;border-radius:99px;margin:0 auto .2rem auto;'
            f'{"background:#0028a5" if done else "border:2px solid #0028a5" if today else "border:1.5px solid #c5cad3"}">'
            f'</div>{label}</div>' for label, done, today in s.week)
        practised_today = any(done and today for _, done, today in s.week)
        if s.streak and not practised_today:
            note = f"One task today keeps your {s.streak}-day streak."
        elif s.streak:
            note = f"Done for today: {s.streak}-day streak."
        else:
            note = "Solve a task today to start a streak."
        st.html(f'<b>This week</b><div class="week">{days}</div><div class="small muted">{ui.h(note)}</div>'
                f'<hr style="margin:.6rem 0"><div class="small"><b>{s.xp_week:,} XP</b> this week</div>'
                f'<div class="small muted" style="margin-top:.3rem">{ui.h(board_note())}</div>')

st.markdown("### Learning path")
with st.container(key="card_path"):
    to_go = s.tasks_total - s.tasks_solved
    st.html(f'<div style="display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap" class="small">'
            f'<b>{s.tasks_solved} of {s.tasks_total} tasks solved · {to_go} to go until you finish the course</b>'
            f'<span class="muted">{s.units_mastered} of {s.units_with_tasks} units mastered</span></div>'
            f'{ui.bar(s.tasks_solved, s.tasks_total)}')

for start in range(0, len(s.units), 5):
    for col, up in zip(st.columns(5), s.units[start:start + 5]):
        place = format_range(slide_range(up.unit, slides))    # only with the student's own slides
        count = f"{up.solved} of {up.total} task{'s' if up.total != 1 else ''}" if up.total else "No tasks yet"
        with col.container(key=f"card_unit_{up.unit.id}"):
            st.html(f'<div style="display:flex;justify-content:space-between;align-items:center;gap:.3rem">'
                    f'<span class="eyebrow">Unit {up.unit.id}</span>{ui.status_tag(up.status)}</div>'
                    f'<div style="font-weight:600;margin:.35rem 0 .1rem 0;min-height:2.6em">{ui.h(up.unit.name)}</div>'
                    f'<div class="muted" style="font-size:.78rem;min-height:1.2em">{ui.h(place)}</div>'
                    f'{ui.bar(up.solved, up.total)}<div class="small">{count}</div>')
            if up.total and st.button("Practise", key=f"open_{up.unit.id}", width="stretch", type="tertiary"):
                ui.open_practice(up.unit.id)
