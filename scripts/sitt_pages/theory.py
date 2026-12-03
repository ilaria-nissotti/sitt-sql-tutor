"""Theory: where you are in the course, topics, explanations, your slides and check-yourself
questions (design page 3). The chat ("ask a theory question") comes later: it must read the
slides, and they are confidential, so it needs a model that runs on the student's own computer."""

import streamlit as st

from sitt.concepts import get_concept
from sitt.profile_store import get_profile
from sitt.slide_picker import open_slide
from sitt.ui.student import all_tasks, check_questions, on_check_answered, open_practice, slide_map, summary
from sitt.ui.style import esc
from sitt.units import format_range, load_units, slide_range, tasks_in

s = summary()
tasks = all_tasks()
units = list(load_units())
slides = slide_map()

if st.session_state.get("theory_unit") not in [u.id for u in units]:
    st.session_state["theory_unit"] = s.level.id
selected = next(u for u in units if u.id == st.session_state["theory_unit"])

# Where you are in the course
with st.container(border=True):
    left, right = st.columns([2, 1])
    left.markdown("**Where you are in the course**")
    right.markdown(f'<div style="text-align:right" class="sitt-muted">{s.units_mastered} of {s.units_with_tasks} '
                   f'units mastered · {s.tasks_solved} of {s.tasks_total} tasks solved</div>', unsafe_allow_html=True)
    chips = []
    for up in s.units:
        if up.unit.id == selected.id and up.unit.id != s.level.id and not up.mastered:
            css, label = "sitt-chip-topic", "This topic"
        elif up.mastered:
            css, label = "sitt-chip-mastered", "Mastered"
        elif up.unit.id == s.level.id:
            css, label = "sitt-chip-here", "You are here"
        else:
            css, label = "", "Open" if up.total else "No tasks yet"
        chips.append(f'<div class="sitt-chip {css}"><b>{up.unit.id} · {label}</b>{esc(up.unit.short)}</div>')
    st.markdown(f'<div class="sitt-map">{"".join(chips)}</div>', unsafe_allow_html=True)
    if selected.id > s.level.id:
        st.markdown(f'<span class="sitt-muted">You are practising unit {s.level.id}. This topic is unit '
                    f'{selected.id}, which comes later.</span>', unsafe_allow_html=True)

topics, main, used = st.columns([1, 2.4, 1.1], gap="medium")

with topics, st.container(border=True):
    st.markdown("**Topics**")
    for u in units:
        if st.button(f"{u.id} · {u.name}", key=f"topic_{u.id}", width="stretch",
                     type="primary" if u.id == selected.id else "secondary"):
            st.session_state["theory_unit"] = u.id
            st.rerun()
    st.caption("SQL topics for now. Other parts of the course (ER model, relational algebra) come later.")

with main, st.container(border=True):
    st.markdown(f"### {esc(selected.name)}")
    place = format_range(slide_range(selected, slides))
    st.markdown(f'<span class="sitt-muted">Unit {selected.id}{" · your " + esc(place) if place else ""}</span>',
                unsafe_allow_html=True)
    for cid in selected.concepts:
        c = get_concept(cid)
        st.markdown(f"**{esc(c.name)}**")
        st.write(c.card)

    # Check yourself
    answered = {e.item for e in get_profile().events if e.kind == "check"}
    for q in [q for q in check_questions() if q["unit"] == selected.id]:
        with st.container(border=True):
            done = q["id"] in answered
            st.markdown(f'<p class="sitt-kicker">Check yourself{" · answered ✓" if done else " · +10 XP"}</p>',
                        unsafe_allow_html=True)
            st.markdown(f"**{esc(q['question'])}**")
            choice = st.radio("Your answer", list(range(len(q["options"]))), index=None, key=f"q_{q['id']}",
                              format_func=lambda i, q=q: q["options"][i], label_visibility="collapsed")
            if st.button("Check", key=f"check_{q['id']}", disabled=choice is None):
                if choice == q["answer"]:
                    gains = on_check_answered(q["id"])
                    st.session_state[f"q_result_{q['id']}"] = ("right", sum(xp for _, xp in gains))
                else:
                    st.session_state[f"q_result_{q['id']}"] = ("wrong", 0)
                st.rerun()
            result = st.session_state.get(f"q_result_{q['id']}")
            if result and result[0] == "right":
                st.success("Right! " + q["explain"] + (f" +{result[1]} XP" if result[1] else ""))
            elif result:
                st.warning("Not quite. Think about it once more, or look at the explanation above and your slides.")

    n_tasks = len(tasks_in(selected.id, tasks))
    if st.button(f"Practise this topic ({n_tasks} task{'s' if n_tasks != 1 else ''})", type="primary",
                 disabled=not n_tasks):
        open_practice(selected.id)

    st.divider()
    st.text_input("Ask a theory question", placeholder="Coming later", disabled=True)
    st.caption("A chat that answers from your slides is planned. Your slides are confidential, so it will "
               "use a model that runs on your own computer, never an online service.")

with used, st.container(border=True):
    st.markdown("**Your slides**")
    if not slides:
        st.caption("Upload your lecture slides in the sidebar: the slides for this topic then appear here.")
    else:
        found = False
        for cid in selected.concepts:
            intro, example = slides.intro(cid), slides.explain(cid)
            if not intro:
                continue
            found = True
            st.markdown(f'<span class="sitt-muted">{esc(get_concept(cid).name)}</span>', unsafe_allow_html=True)
            for label, p in [("Introduced", intro)] + ([("Example", example)] if example and example != intro else []):
                if st.button(f"🔍 {label} · Lecture {p[0]}, slide {p[1]}", key=f"slide_{cid}_{label}",
                             width="stretch"):
                    open_slide(*p)
                    st.rerun()
        if not found:
            st.caption("This topic was not found in your slides.")
