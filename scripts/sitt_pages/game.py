"""Game: streak, XP, level, badges and the leaderboard (design page 4)."""

import streamlit as st

from sitt.progress import (FREEZES_PER_MONTH, XP_BY_HINTS, XP_CHECK, XP_DAILY, XP_UNIT_MASTERED,
                           clean_nickname)
from sitt.profile_store import get_profile, set_profile
from sitt.ui.student import summary
from sitt.ui.style import esc

s = summary()
profile = get_profile()

st.markdown('<div class="sitt-title">Game</div><span class="sitt-muted">Your progress in the course: streak, XP, '
            'badges and the weekly leaderboard.</span>', unsafe_allow_html=True)


def tile(col, icon: str, label: str, value: str, note: str, flame: bool = False) -> None:
    with col, st.container(border=True):
        st.markdown(f'<div class="sitt-tile"><div class="sitt-tile-icon{" sitt-tile-flame" if flame else ""}">'
                    f'{icon}</div><div><div class="sitt-tile-label">{esc(label)}</div>'
                    f'<div class="sitt-tile-value">{esc(value)}</div>'
                    f'<div class="sitt-muted">{esc(note)}</div></div></div>', unsafe_allow_html=True)


cols = st.columns(4)
freeze = f"{s.freezes_left} freeze day{'s' if s.freezes_left != 1 else ''} left this month"
tile(cols[0], "🔥", "Streak", f"{s.streak} day{'s' if s.streak != 1 else ''}", freeze, flame=True)
tile(cols[1], "⭐", "XP", f"{s.xp_total:,}", f"{s.xp_week:,} XP this week")
tile(cols[2], "🏆", "Level", f"{s.level.id} · {s.level.short}", f"{s.units_mastered} of {s.units_with_tasks} units mastered")
tile(cols[3], "✅", "Tasks", f"{s.tasks_solved} of {s.tasks_total}", f"{s.tasks_total - s.tasks_solved} to go")

badges_col, board_col = st.columns([2.3, 1], gap="medium")

with badges_col, st.container(border=True):
    earned = [b for b in s.badges if b.earned]
    head, count = st.columns([1, 1])
    head.markdown("**Badges**")
    count.markdown(f'<div style="text-align:right" class="sitt-muted">{len(earned)} earned · '
                   f'{len(s.badges) - len(earned)} open</div>', unsafe_allow_html=True)
    ordered = earned + [b for b in s.badges if not b.earned]
    for start in range(0, len(ordered), 3):
        row = st.columns(3)
        for col, b in zip(row, ordered[start:start + 3]):
            note = f"Earned · {b.text}" if b.earned else f"Open · {b.progress or b.text}"
            col.markdown(f'<div class="sitt-badge{"" if b.earned else " sitt-badge-open"}">'
                         f'<div class="sitt-badge-icon">{b.icon}</div><div>'
                         f'<div class="sitt-badge-name">{esc(b.name)}</div>'
                         f'<div class="sitt-badge-note">{esc(note)}</div></div></div>', unsafe_allow_html=True)
            col.write("")
    st.divider()
    st.markdown("**How you earn XP**")
    st.markdown(f'<span class="sitt-muted">+{XP_BY_HINTS[0]} solved without a hint · +{XP_BY_HINTS[1]} with 1 hint · '
                f'+{XP_BY_HINTS[2]} with 2 · +{XP_BY_HINTS[3]} with 3 · +{XP_DAILY} daily practice · '
                f'+{XP_UNIT_MASTERED} unit mastered · +{XP_CHECK} check-yourself question · '
                f'no XP for speed or after viewing the solution · {FREEZES_PER_MONTH} freeze day per month '
                f'keeps your streak</span>', unsafe_allow_html=True)

with board_col, st.container(border=True):
    st.markdown("**Weekly leaderboard**")
    st.markdown('<span class="sitt-muted">Opt-in · nicknames only</span>', unsafe_allow_html=True)
    name = profile.nickname or "You"
    st.markdown(f'<div class="sitt-board-row sitt-board-you"><span>{esc(name)}</span>'
                f'<span>{s.xp_week:,} XP</span></div>', unsafe_allow_html=True)
    st.caption("Comparing with other students comes with the shared database. Until then your progress "
               "is stored only in this browser.")
    with st.form("nickname", border=False):
        nick = st.text_input("Your nickname", value=profile.nickname, max_chars=24,
                             placeholder="e.g. tuple_tina")
        if st.form_submit_button("Save nickname"):
            set_profile(type(profile)(profile.id, clean_nickname(nick), profile.events))
            st.rerun()

with st.expander("Your XP history"):
    if not s.ledger:
        st.caption("No XP yet. Solve a task in Practice to earn your first XP.")
    for day, reason, xp in reversed(s.ledger[-30:]):
        st.markdown(f'<span class="sitt-muted">{esc(day)}</span> · {esc(reason)} · **+{xp} XP**',
                    unsafe_allow_html=True)
