"""Theory: where you are in the course, topics, explanations, check-yourself questions, your
slides, and a theory chat (design page 3).

Explanations are the concept cards (data/concepts.json), questions come from data/checks.json
(+10 XP the first time), slides from the student's own PDFs (read in the browser). The chat
(sitt.chat) answers from the model's general knowledge: it never sees the slides."""

import streamlit as st

import ui
from sitt.chat import ChatError, answer_theory
from sitt.concepts import get_concept
from sitt.llm import LLMError
from sitt.profile_store import get_profile
from sitt.progress import XP_CHECK
from sitt.slide_picker import open_slide
from sitt.ui.student import all_tasks, check_questions, on_check_answered, slide_map, summary
from sitt.units import format_range, load_units, slide_range, tasks_in

ss = st.session_state
s = summary()
tasks = all_tasks()
units = list(load_units())
slides = slide_map()

if ss.get("theory_unit") not in [u.id for u in units]:
    ss["theory_unit"] = s.level.id
selected = next(u for u in units if u.id == ss["theory_unit"])
chat_log = ss.setdefault("theory_chat", [])

# Active Recall notes last only while the same topic is open: another topic clears them.
if ss.get("recall_unit") != selected.id:
    for k in [k for k in ss if str(k).startswith("recall_note_")]:
        del ss[k]
    ss["recall_unit"] = selected.id


def ask():
    question = ss.get("theory_q", "").strip()
    if not question:
        return
    chat_log.append(("me", question))
    try:
        with st.spinner("The tutor is thinking…"):
            answer = answer_theory(question, units, ui.llm_client())
        chat_log.append(("bot", answer))
        if answer["unit"] and not answer["redirect"]:
            ss["theory_unit"] = answer["unit"]          # show the topic the question was about
    except (ChatError, LLMError) as error:
        chat_log.append(("error", str(error)))


def pick(unit_id):
    ss["theory_unit"] = unit_id


@st.dialog("🧠 Active Recall", width="medium")
def active_recall(unit):
    """A window over the page, so the explanation is hidden while you write from memory."""
    # Streamlit puts a dialog at the top centre of the screen: lay it exactly over the middle column
    # (explanation + theory chat), so that column is hidden while you write from memory.
    st.html("""<script>
      function placeRecall(tries) {
        const overlay = document.querySelector('.stDialog');
        const panel = overlay && overlay.firstElementChild;
        const card = document.querySelector('.st-key-card_concepts');
        const col = card && card.closest('[data-testid="stColumn"]');
        if (!panel || !col) { if (tries < 40) requestAnimationFrame(() => placeRecall(tries + 1)); return; }
        const r = col.getBoundingClientRect();
        const top = Math.max(8, r.top), bottom = Math.min(window.innerHeight - 8, r.bottom);
        const set = (el, k, v) => el.style.setProperty(k, v, 'important');
        set(overlay, 'justify-content', 'flex-start');
        set(overlay, 'padding', top + 'px 0 0 ' + r.left + 'px');
        set(panel, 'margin', '0');
        set(panel, 'width', r.width + 'px');
        set(panel, 'min-width', '0');
        set(panel, 'max-width', 'none');
        set(panel, 'min-height', Math.max(320, bottom - top) + 'px');
      }
      placeRecall(0);
      window.addEventListener('resize', () => placeRecall(0));
    </script>""", unsafe_allow_javascript=True)
    st.html(f'<b>{ui.h(unit.name)}</b>'
            '<div class="muted small" style="margin-top:.2rem">Write down from memory what you just learned: '
            'the key terms, what they do, an example. Then show the theory again and compare.</div>'
            # no "Press ⌘+Enter to apply" under the text field: the button below is the way on
            '<style>.stDialog [data-testid="InputInstructions"] {display: none;}</style>')
    # Streamlit forgets a widget's value once the window is closed: keep a copy under a second key.
    saved, key = f"recall_note_{unit.id}", f"recall_{unit.id}"
    st.text_area("What I just learned", value=ss.get(saved, ""), key=key, height=200,
                 placeholder="In my own words: …", label_visibility="collapsed",
                 on_change=lambda: ss.update({saved: ss[key]}))
    if st.button("Show the theory again", key=f"recall_done_{unit.id}", type="primary"):
        ss[saved] = ss[key]
        st.rerun()                      # closes the window: the theory is visible again


# Where you are in the course ----------------------------------------------------------------
with st.container(key="card_where"):
    st.html(f'<div style="display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap">'
            f'<b>Where you are in the course</b><span class="small muted">{s.units_mastered} of '
            f'{s.units_with_tasks} units mastered · {s.tasks_solved} of {s.tasks_total} tasks solved</span></div>')
    boxes = ""
    for up in s.units:
        if up.unit.id == selected.id and up.unit.id != s.level.id and not up.mastered:
            cls, label = "ask", "This topic"
        elif up.mastered:
            cls, label = "done", "Mastered"
        elif up.unit.id == s.level.id:
            cls, label = "here", "You are here"
        else:
            cls, label = "", "Open" if up.total else "No tasks yet"
        boxes += f'<div class="unitbox {cls}"><b>{up.unit.id} · {label}</b><br>{ui.h(up.unit.short)}</div>'
    st.html(f'<div class="unitgrid">{boxes}</div>')
    if selected.id > s.level.id:
        st.html(f'<div class="small muted" style="margin-top:.4rem">You are practising unit {s.level.id}. '
                f'This topic is unit {selected.id}, which comes later.</div>')

with st.container(key="cols3"):
    topics_col, main_col, slides_col = st.columns([1, 2.6, 1.2], gap="medium")

with topics_col:
    with st.container(key="card_topics"):
        st.html("<b>Topics</b>")
        for u in units:
            st.button(f"{u.id} · {u.name}", key=f"topic_{u.id}", width="stretch", on_click=pick, args=(u.id,),
                      type="primary" if u.id == selected.id else "tertiary")

with main_col:
    with st.container(key="card_concepts"):
        place = format_range(slide_range(selected, slides))
        st.markdown(f"### {ui.h(selected.name)}")
        st.html(f'<div class="muted small">Unit {selected.id}{" · your " + ui.h(place) if place else ""}</div>')
        recalled = ss.get(f"recall_note_{selected.id}", "").strip()
        if recalled:                    # what was written in Active Recall, to compare with the theory below
            st.html(f'<div class="small" style="margin-top:.6rem;padding:.6rem .8rem;background:#e6eaf6;'
                    f'border-radius:8px"><b>Your Active Recall</b><div style="white-space:pre-line;'
                    f'margin-top:.2rem">{ui.h(recalled)}</div></div>')
        for cid in selected.concepts:
            c = get_concept(cid)
            st.html(f'<div style="margin-top:.8rem"><b>{ui.h(c.name)}</b>'
                    f'<div class="small" style="margin-top:.2rem">{ui.h(c.card)}</div></div>')

        answered = {e.item for e in get_profile().events if e.kind == "check"}
        for q in [q for q in check_questions() if q["unit"] == selected.id]:
            with st.container(key=f"card_check_{q['id']}"):
                done = q["id"] in answered
                st.html(f'<div class="eyebrow">Check yourself · {"answered ✓" if done else f"+{XP_CHECK} XP"}</div>'
                        f'<div class="small" style="margin:.4rem 0;font-weight:600">{ui.h(q["question"])}</div>')
                choice = st.radio("Your answer", list(range(len(q["options"]))), index=None, key=f"q_{q['id']}",
                                  format_func=lambda i, q=q: q["options"][i], label_visibility="collapsed")
                if st.button("Check", key=f"check_{q['id']}", disabled=choice is None):
                    if choice == q["answer"]:
                        gains = on_check_answered(q["id"])
                        ss[f"q_result_{q['id']}"] = ("right", sum(xp for _, xp in gains))
                    else:
                        ss[f"q_result_{q['id']}"] = ("wrong", 0)
                    st.rerun()
                result = ss.get(f"q_result_{q['id']}")
                if result and result[0] == "right":
                    st.success("Right! " + q["explain"] + (f" +{result[1]} XP" if result[1] else ""))
                elif result:
                    st.warning("Not quite. Think about it once more, or read the explanation above and your slides.")

        n_tasks = len(tasks_in(selected.id, tasks))
        if st.button(f"Practise this topic ({n_tasks} task{'s' if n_tasks != 1 else ''})", type="primary",
                     disabled=not n_tasks):
            ui.open_practice(selected.id)

    with st.container(key="card_chat"):
        st.html('<b>Ask a theory question</b><div class="muted small">About concepts, not about solving a task: '
                'for tasks the tutor sends you to Practice. The answers do not use your slides.</div>')
        for n, (kind, msg) in enumerate(chat_log):
            if kind == "me":
                st.html(f'<div style="display:flex;justify-content:flex-end"><div class="bubble me">{ui.h(msg)}</div></div>')
                continue
            if kind == "error":
                st.html(f'<div class="bubble bot" style="color:#b42318">{ui.h(msg)}</div>')
                continue
            html = f'<div class="bubble bot" style="white-space:pre-line">{ui.h(msg["text"])}'
            if msg.get("steps"):
                html += "<div style='margin-top:.5rem;white-space:normal'>" + "".join(
                    f'<span class="chip{" on" if x.get("highlight") else ""}">{ui.h(x["label"])}</span>'
                    for x in msg["steps"]) + "</div>"
            st.html(html + "</div>")
            if msg.get("redirect") and st.button("Open Practice", key=f"open_practice_{n}", type="primary"):
                ui.open_practice(selected.id)
            quiz = msg.get("quiz")
            if quiz:
                with st.container(key=f"card_quiz_{n}"):
                    st.html(f'<div class="eyebrow">Check yourself</div>'
                            f'<div class="small" style="margin:.4rem 0">{ui.h(quiz["question"])}</div>')
                    choice = st.pills("Answer", quiz["options"], key=f"quiz_{n}", label_visibility="collapsed")
                    if choice == quiz["answer"]:
                        st.success(f"Right. {quiz['explain']}")
                    elif choice:
                        st.warning(quiz.get("wrong") or "Not quite. Try again.")
        with st.form("theory_form", clear_on_submit=True, border=False):
            st.text_input("Ask a theory question", key="theory_q", placeholder="What does a foreign key do?",
                          label_visibility="collapsed")
            st.form_submit_button("Send", type="primary", on_click=ask)

with slides_col:
    with st.container(key="card_slides"):
        st.html("<b>Your slides</b>")
        if not slides:
            ui.empty("Upload your lecture slides in the sidebar (› at the top left): the slides for this "
                     "topic then appear here. They stay on your computer.")
        else:
            found = False
            for cid in selected.concepts:
                intro, example = slides.intro(cid), slides.explain(cid)
                if not intro:
                    continue
                found = True
                st.html(f'<div class="small muted" style="margin-top:.4rem">{ui.h(get_concept(cid).name)}</div>')
                for label, p in [("Introduced", intro)] + ([("Example", example)] if example and example != intro else []):
                    if st.button(f"🔍 {label} · Lecture {p[0]}, slide {p[1]}", key=f"slide_{cid}_{label}",
                                 width="stretch"):
                        open_slide(*p)
                        st.rerun()
            if not found:
                ui.empty("This topic was not found in your slides.")

    # Active recall: write down from memory what you just learned, then compare -----------------
    if st.button("🧠 Active Recall", key="recall_toggle", width="stretch", type="primary"):
        active_recall(selected)
