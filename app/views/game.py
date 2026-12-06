"""Game: streak, XP, level, badges and the weekly leaderboard (design page 4).

All numbers are computed from the student's progress events (sitt.progress)."""

import streamlit as st

import ui
from sitt.profile_store import get_profile, set_profile
from sitt.progress import (FREEZES_PER_MONTH, XP_BY_HINTS, XP_CHECK, XP_DAILY, XP_UNIT_MASTERED,
                           clean_nickname)
from sitt.ui.student import summary

s = summary()
profile = get_profile()

st.markdown("## Game")
st.html('<div class="muted">Your progress in the course: streak, XP, badges and the weekly leaderboard.</div>')

freeze = f"{s.freezes_left} freeze day{'s' if s.freezes_left != 1 else ''} left this month"
stats = [
    ("🔥", "Streak", f"{s.streak} day{'s' if s.streak != 1 else ''}", freeze),
    ("⭐", "XP", f"{s.xp_total:,}", f"{s.xp_week:,} XP this week"),
    ("🏆", "Level", f"{s.level.id} · {s.level.short}", f"{s.units_mastered} of {s.units_with_tasks} units mastered"),
    ("✓", "Tasks", f"{s.tasks_solved} of {s.tasks_total}", f"{s.tasks_total - s.tasks_solved} to go"),
]
for col, (icon, label, value, sub) in zip(st.columns(4), stats):
    with col.container(key=f"card_stat_{label}"):
        st.html(f'<div class="stat"><div class="ic">{icon}</div><div><div class="small muted">{label}</div>'
                f'<div class="val">{ui.h(value)}</div><div class="small muted">{ui.h(sub)}</div></div></div>')

earned = [b for b in s.badges if b.earned]
ordered = earned + [b for b in s.badges if not b.earned]
left, right = st.columns([2.2, 1], gap="medium")
with left:
    with st.container(key="card_badges"):
        st.html(f'<div style="display:flex;justify-content:space-between"><b>Badges</b>'
                f'<span class="small muted">{len(earned)} earned · {len(ordered) - len(earned)} open</span></div>')
        cards = "".join(
            f'<div class="badge {"earned" if b.earned else ""}"><div class="ic">{b.icon}</div>'
            f'<div><b class="small">{ui.h(b.name)}</b><div class="muted" style="font-size:.75rem">'
            f'{ui.h(("Earned · " + b.text) if b.earned else ("Open · " + (b.progress or b.text)))}</div></div></div>'
            for b in ordered)
        st.html(f'<div class="badgegrid">{cards}</div>')
        earn = [("✓", XP_BY_HINTS[0], "solved without a hint"), ("▤", XP_BY_HINTS[1], "with 1 hint"),
                ("▦", XP_BY_HINTS[2], "with 2 hints"), ("▥", XP_BY_HINTS[3], "with 3 hints"),
                ("📅", XP_DAILY, "daily practice"), ("🏆", XP_UNIT_MASTERED, "unit mastered"),
                ("📖", XP_CHECK, "check-yourself question")]
        items = "".join(f'<span style="margin-right:1.2rem;white-space:nowrap">{i} <b>+{x}</b> {t}</span> '
                        for i, x, t in earn)
        st.html(f'<hr style="margin:.6rem 0"><b class="small">How you earn XP</b>'
                f'<div class="small" style="margin-top:.4rem;line-height:1.9">{items}</div>'
                f'<div class="small muted">No XP for speed or after viewing the solution. '
                f'{FREEZES_PER_MONTH} freeze day per month keeps your streak.</div>')

with right:
    with st.container(key="card_leaderboard"):
        st.html(f'<b>🏆 Weekly leaderboard</b><div class="muted" style="font-size:.75rem">Opt-in · nicknames only</div>'
                f'<div class="lb me" style="margin-top:.7rem"><span class="rk">1</span>{ui.h(profile.nickname or "You")}'
                f'<span class="xp">{s.xp_week:,} XP</span></div>'
                f'<p class="small muted" style="margin-top:.7rem">Other students appear here with the shared '
                f'database. Until then your progress is saved only in this browser.</p>')
        with st.form("nickname", border=False):
            nick = st.text_input("Your nickname", value=profile.nickname, max_chars=24, placeholder="e.g. tuple_tina")
            if st.form_submit_button("Save nickname"):
                set_profile(type(profile)(profile.id, clean_nickname(nick), profile.events))
                st.rerun()

with st.expander("Your XP history"):
    if not s.ledger:
        st.caption("No XP yet. Solve a task in Practice to earn your first XP.")
    for day, reason, xp in reversed(s.ledger[-30:]):
        st.html(f'<div class="small"><span class="muted">{ui.h(day)}</span> · {ui.h(reason)} · <b>+{xp} XP</b></div>')
