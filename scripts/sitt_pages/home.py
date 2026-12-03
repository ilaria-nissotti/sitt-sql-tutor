"""Home: continue where you stopped, this week, and the learning path (design page 1)."""

import streamlit as st

from sitt.progress import task_position
from sitt.ui.student import all_tasks, open_practice, slide_map, summary
from sitt.ui.style import esc, progress_bar, status_badge
from sitt.units import format_range, slide_range

s = summary()
tasks = all_tasks()

hero, week = st.columns([2.6, 1], gap="medium")

with hero:
    with st.container(key="sitt_hero"):
        st.markdown('<p class="sitt-kicker">Continue where you stopped</p>', unsafe_allow_html=True)
        unit = s.continue_unit
        st.markdown(f"<h2>Unit {unit.id} · {esc(unit.name)}</h2>", unsafe_allow_html=True)
        up = next(u for u in s.units if u.unit.id == unit.id)
        if s.next_task is not None:
            _, pos, count = task_position(s.next_task, tasks)
            line = f"Task {pos} of {count}."
            if up.no_hint:
                line += f" You have solved {up.no_hint} task{'s' if up.no_hint != 1 else ''} in this unit without a hint."
            st.markdown(f"<p>{esc(line)}</p>", unsafe_allow_html=True)
            if st.button("Continue task", key="continue"):
                open_practice(unit.id, s.next_task.id)
        else:
            st.markdown("<p>You have solved every task of this unit.</p>", unsafe_allow_html=True)
            if st.button("Practise this unit again", key="continue"):
                open_practice(unit.id)

with week:
    with st.container(border=True):
        st.markdown("**This week**")
        dots = "".join(
            f'<div class="sitt-day"><div class="sitt-dot{" sitt-dot-done" if done else ""}'
            f'{" sitt-dot-today" if is_today else ""}"></div>{day}</div>' for day, done, is_today in s.week)
        st.markdown(f'<div class="sitt-week">{dots}</div>', unsafe_allow_html=True)
        practised_today = any(done and is_today for _, done, is_today in s.week)
        if s.streak and not practised_today:
            msg = f"One task today keeps your {s.streak}-day streak."
        elif s.streak:
            msg = f"Done for today: {s.streak}-day streak."
        else:
            msg = "Solve a task today to start a streak."
        st.markdown(f'<span class="sitt-muted">{esc(msg)}</span>', unsafe_allow_html=True)
        st.divider()
        st.markdown('<span class="sitt-muted"><b>Leaderboard</b> · coming soon: compare your weekly XP with '
                    'other students (opt-in, nicknames only).</span>', unsafe_allow_html=True)

st.markdown("### Learning path")
with st.container(border=True):
    left, right = st.columns([3, 1])
    to_go = s.tasks_total - s.tasks_solved
    left.markdown(f"**{s.tasks_solved} of {s.tasks_total} tasks solved** · {to_go} to go until you finish the course")
    right.markdown(f'<div style="text-align:right" class="sitt-muted">{s.units_mastered} of '
                   f'{s.units_with_tasks} units mastered</div>', unsafe_allow_html=True)
    st.markdown(progress_bar(s.tasks_solved / max(1, s.tasks_total)), unsafe_allow_html=True)

slides = slide_map()
for row_start in range(0, len(s.units), 5):
    cols = st.columns(5, gap="small")
    for col, up in zip(cols, s.units[row_start:row_start + 5]):
        with col, st.container(border=True):
            place = format_range(slide_range(up.unit, slides))
            st.markdown(
                f'<div class="sitt-unit-head"><span class="sitt-unit-no">UNIT {up.unit.id}</span>'
                f'{status_badge(up.status)}</div>'
                f'<div class="sitt-unit-name">{esc(up.unit.name)}</div>'
                f'<div class="sitt-muted" style="min-height:1.3em">{esc(place)}</div>'
                + progress_bar(up.solved / up.total if up.total else 0)
                + f'<div class="sitt-muted">{up.solved} of {up.total} task{"s" if up.total != 1 else ""}</div>', unsafe_allow_html=True)
            if st.button("Practise", key=f"unit_{up.unit.id}", width="stretch", disabled=not up.total):
                open_practice(up.unit.id)
