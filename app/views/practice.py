"""Practice: solve a task, see the result, get hints, see how the query runs.

Layout:  one header row: unit choice · task and progress · mastery · previous / next / next unit
         task and schema | your query (start again ↺), sample rows and step by step below it, your result | tutor
(The schema sits under the task, next to the editor, so looking up a column needs no scrolling.)
Checking: sitt.checker (no LLM). The editor marks the diagnosed mistakes (①, ②). Hints: sitt.hints
with SITT_MODEL / SITT_STRATEGY (default self_check_ladder: three levels), with the hint cache and
the daily hint limit. The logic is shared with scripts/sitt_app.py via sitt.ui.practice, so both
apps behave the same; this file only draws it in the design.
A/B test (sitt.ab_test, on unless SITT_AB_TEST=off): each hint is written by two prompts, shown as
Option A and B; the student picks one (and may say why) before the next hint; the vote is saved.

Testing mode (sidebar of app/main.py, see sitt.ui.testing): hints come from the model and strategy
chosen there, exactly as on the testing page scripts/app.py (sitt.ui.practice with testing=True):
model, strategy and settings in each hint's label, leak warnings instead of held-back hints, several
models side by side with "Ask again", the reference solution and the prompt on request. No XP, no
hint cache and no daily hint limit, as on the testing page.
"""


import streamlit as st

import ui
from sitt import ab_test
from sitt.chat import ChatError, answer_task_question
from sitt.checker import check_query
from sitt.database import table_preview, table_schema
from sitt.hints import generate_hint
from sitt.llm import LLMError
from sitt.profile_store import get_profile
from sitt.progress import solve_xp, solved_ids
from sitt.slides import INCIDENTAL_CONCEPTS, format_slides
from sitt.sql_editor import sql_editor
from sitt.stepper import step_through
from sitt.strategies import available_strategies
from sitt.ui.practice import (HINT_LEVELS, MAX_HINTS, SHORT_NAMES, SHOWN_ROWS, columns_note, compare_with_expected,
                              covered_by, editor_marks, expected_box, hint_link, mistake_concepts,
                              query_problems, reset_task, show_slide_button, task_state)
from sitt.ui.practice import _run as run_statement   # Run query: SELECT, or DML on a throw-away copy
from sitt.ui.practice import _ask_again as ask_again_testing          # testing: last hint once more per model
from sitt.ui.practice import _ask_for_hint as ask_hint_testing        # testing: one model or several at once
from sitt.ui.student import STRATEGY, all_tasks, hint_cache, hint_limit, on_solved, slide_map, summary, today
from sitt.ui.testing import testing_choice
from sitt.units import load_units, tasks_in

# The "Expected result" box on the task card (row count, columns, example rows) is HIDDEN FOR NOW:
# the task text now names the expected columns (columns_note), and the box gave away too much at the
# start. The code is kept: set this to True to show the box again.
SHOW_EXPECTED_RESULT = False

s = st.session_state
tasks = all_tasks()
summ = summary()
profile = get_profile()
slides = slide_map()
units = [u for u in load_units() if tasks_in(u.id, tasks)]
unit_ids = [u.id for u in units]

# Which unit and task: chosen on Home/Theory, else where the student stopped -----------------
if s.get("practice_unit") not in unit_ids:
    s["practice_unit"] = summ.continue_unit.id if summ.continue_unit.id in unit_ids else unit_ids[0]
# Unit choice and "Next unit →" side by side (the button is added below, once next_unit is known)
unit_row = st.container(horizontal=True, gap="small", vertical_alignment="center")
with unit_row:
    unit_id = st.selectbox("Unit", unit_ids, key="practice_unit", label_visibility="collapsed", width=360,
                           format_func=lambda i: f"Unit {i} · {next(u.name for u in units if u.id == i)}")
unit = next(u for u in units if u.id == unit_id)
unit_tasks = tasks_in(unit.id, tasks)
ids = [t.id for t in unit_tasks]
solved = solved_ids(profile)
if s.get("practice_task") not in ids:
    s["practice_task"] = next((t.id for t in unit_tasks if t.id not in solved), ids[0])
pos = ids.index(s["practice_task"])
task = unit_tasks[pos]
state = task_state(task)                      # sql, run, check, checked_sql, hints (shared with sitt_app)
state.setdefault("chat", [])                  # "Ask about this task" messages (only in this app)
unit_progress = next(u for u in summ.units if u.unit.id == unit.id)
is_select = task.kind == "select"
testing = testing_choice()                    # None = the student app as students see it
opts = testing.practice_options(slides) if testing else None
if testing and testing.show_solution:
    state["solution_seen"] = True


def go_to(i):
    s["practice_task"] = ids[i]


next_unit = next((u for u in units if u.id > unit.id), None)


def go_to_next_unit():
    """Open the next unit at its first unsolved task."""
    s["practice_unit"] = next_unit.id
    s.pop("practice_task", None)



def how_it_runs():
    """How the query runs: clause by clause, no LLM (sitt.stepper). Content of the toolbar popover."""
    run, check = state["run"], state["check"]
    shown_sql = state["checked_sql"] if check else state.get("ran_sql", "")
    ok = (check and check.status != "error") or (run and "columns" in run)
    if not (is_select and ok and shown_sql.strip()):
        st.caption("Run or check a query first: then you see here how the database runs it, step by step."
                   if is_select else "Step by step is only shown for SELECT queries.")
        return
    result = step_through(shown_sql, task.db_id, task.setup_sql)
    if result["error"]:
        st.caption(result["error"])
        return
    steps = result["steps"]
    wrong_rows = check and not check.correct and check.got_count != check.expected_count
    focus = next((i for i, x in enumerate(steps) if x["key"] == "WHERE"), None) if wrong_rows else None
    cards = ""
    for i, step in enumerate(steps):
        clause = step["clause"] if len(step["clause"]) < 34 else step["clause"][:32] + "…"
        cards += (f'<div class="step{" on" if i == focus else ""}">'
                  f'<div class="eyebrow">Step {i + 1} · {step["key"]}</div>'
                  f'<div class="mono">{ui.h(clause)}</div>'
                  f'<div class="big">{ui.h(step["headline"])}</div>'
                  f'<div class="muted small">{ui.h(step["short"])}</div></div>')
    st.html(f'<div class="stepgrid">{cards}</div>')
    if st.button("Step through your query →"):
        s.step_query, s.step_db, s.step_setup, s.step_index = shown_sql, task.db_id, task.setup_sql, 0
        st.switch_page("views/steps.py")


# Header: one row, unit choice · task and progress · mastery · navigation -------------------
with unit_row:
    segs = "".join(
        f'<span style="display:inline-block;width:30px;height:4px;border-radius:2px;margin-right:4px;'
        f'background:{"#0028a5" if t.id in solved else "#93a5e6" if i == pos else "#d9dde5"}"></span>'
        for i, t in enumerate(unit_tasks))
    mastery = ("Unit mastered" if unit_progress.mastered else
               f"Mastery: {unit_progress.no_hint} of {unit_progress.needed} without a hint")
    st.html(f'<div style="display:flex;align-items:center;gap:.9rem;white-space:nowrap">'
            f'<b style="font-size:1.15rem">Task {pos + 1} of {len(unit_tasks)}{" ✓" if task.id in solved else ""}</b>'
            f'<span>{segs}</span><span class="muted small">{ui.h(mastery)}</span></div>', width="content")
    with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
        st.button("← Previous", on_click=go_to, args=(pos - 1,), disabled=pos == 0, width="content")
        st.button("Next →", on_click=go_to, args=(pos + 1,), disabled=pos == len(ids) - 1, width="content")
        if next_unit is not None:
            st.button("Next unit →", on_click=go_to_next_unit, width="content",
                      type="primary" if pos == len(ids) - 1 else "secondary",
                      help=f"Unit {next_unit.id} · {next_unit.name}")

# Three columns: task and schema | your query and result | tutor -----------------------------
with st.container(key="cols3"):
    left, mid, right = st.columns([1.15, 2.05, 1.2], gap="medium")

with left:
    with st.container(key="card_task"):
        tag = ' <span class="tag done">Solved</span>' if task.id in solved else ""
        meta = " · ".join(x for x in (task.topic, f"Difficulty {task.difficulty}/10" if task.difficulty else "") if x)
        note = columns_note(task)              # which columns to show, when the text doesn't say it
        st.html(f'<b>Task {ui.h(task.id)}</b>{tag}<p style="margin:.6rem 0;white-space:pre-line">{ui.h(task.text)}</p>'
                + (f'<p class="small" style="margin:-.2rem 0 .6rem 0">{ui.h(note)}</p>' if note else "")
                + (expected_box(task) if SHOW_EXPECTED_RESULT else "")   # hidden for now, see above
                + f'<div class="muted" style="font-size:.75rem">{ui.h(meta)}</div>')
        if slides:
            # One button per concept of the task that the student's slides introduce.
            places = [(c, slides.intro(c)) for c in task.concepts if c not in INCIDENTAL_CONCEPTS]
            places = [(c, p) for c, p in places if p]
            if places:
                st.html(f'<div class="small" style="margin-top:.5rem">📖 <b>Based on your slides:</b> '
                        f'{ui.h(format_slides(sorted({p for _, p in places})))}</div>')
                lecture = slides.task_lecture(task)
                for c, p in sorted(places, key=lambda cp: (cp[1][0] != lecture, cp[1])):
                    show_slide_button(p, key=f"task_slide_{task.id}_{c}", label=SHORT_NAMES.get(c, c.title()))
    if testing and testing.show_solution:
        with st.container(key="card_solution"):
            st.html('<b>Reference solution</b> <span class="muted small">(testing only)</span>')
            st.code(task.gold_sql, language="sql")

    # Schema under the task, next to the editor: small cards, two side by side when there is room.
    with st.container(key="card_schema"):
        cards = ""
        for table, columns in table_schema(task.db_id).items():
            rows = "".join(
                f'<div class="schemacol"><span style="{"text-decoration:underline" if c.is_key else ""}">'
                f'{ui.h(c.name)}</span>'
                + (f' <span class="ref" title="{ui.h(c.references)}">→ {ui.h(c.references.split(".")[0])}</span>'
                   if c.references else "")
                + '</div>'
                for c in columns)
            cards += (f'<div class="schemacard"><div class="schemahead">{ui.h(table)}</div>'
                      f'<div style="padding:.2rem 0">{rows}</div></div>')
        st.html('<b>Schema</b> <span class="muted" style="font-size:.72rem">keys underlined · → links to '
                f'another table</span><div class="schemagrid">{cards}</div>')

with mid:
    with st.container(key="editor"):
        st.html('<div class="eyebrow">Your query</div>')
        # After "Check answer" the wrong parts of the checked query are marked (①, ②) in the editor.
        marks, missing = [], False
        if state["check"] is not None and not state["check"].correct:
            marks, missing = editor_marks(task, state["checked_sql"])
        sql = sql_editor(f"editor_{task.id}_{s.get('editor_resets', 0)}", value=state["sql"], marks=marks,
                         marked_text=state["checked_sql"], missing=missing)
        state["sql"] = sql
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            run_clicked = st.button("Run query", width="content", key=f"run_{task.id}")
            check_clicked = st.button("Check answer", type="primary", width="content", key=f"check_{task.id}")
            # Start again, right-aligned in the editor
            with st.container(horizontal=True, horizontal_alignment="right", key="tools"):
                if st.button("↺", width="content", key=f"reset_{task.id}", help="Start this task again"):
                    reset_task(task)
                    st.rerun()

    # Tools under the editor, right-aligned: sample rows, step by step (after the first check)
    with st.container(horizontal=True, horizontal_alignment="right", gap="small", key="tools_below"):
        with st.popover("Sample rows"):
            table = st.selectbox("Table", list(table_schema(task.db_id)), key=f"preview_{task.id}")
            cols, rows = table_preview(task.db_id, table, limit=10)
            st.html(ui.table(cols, [(r, "", "") for r in rows]))
        if state.get("checked_once"):          # only after the first "Check answer" of this task
            with st.popover("Step-by-Step"):
                how_it_runs()

    if run_clicked:
        state["check"], state["run"], state["ran_sql"] = None, run_statement(task, sql), sql
        st.rerun()
    if check_clicked:
        state["run"] = None
        state["check"] = check_query(task, sql)
        state["checked_sql"] = sql
        state["checked_once"] = True          # shows the Step-by-Step button in the toolbar
        if state["check"].correct and "gains" not in state and not testing:   # testing: no XP
            state["gains"] = on_solved(task, len(state["hints"]), bool(state.get("solution_seen")))
        st.rerun()   # draw the editor again, now with the marks

    run, check = state["run"], state["check"]
    if run:
        with st.container(key="card_result"):
            if "error" in run:
                st.html(f'<b>Your result</b><p class="small" style="color:#b42318;margin-top:.5rem">'
                        f'{ui.h(run["error"])}</p>')
            elif "message" in run:
                st.html(f'<b>Your result</b><p class="small muted" style="margin-top:.5rem">{ui.h(run["message"])}</p>')
            else:
                n = len(run["rows"])
                st.html(f'<div style="display:flex;justify-content:space-between"><b>Your result</b>'
                        f'<span class="small muted">{n} row{"s" if n != 1 else ""} returned</span></div>'
                        '<p class="small muted" style="margin:.3rem 0">Use <b>Check answer</b> to compare '
                        'with the expected result.</p>')
                show_all = n <= SHOWN_ROWS or st.toggle(f"Show all {n} rows", key=f"all_run_{task.id}")
                st.html(ui.table(run["columns"], [(r, "", "") for r in run["rows"]],
                                 max_rows=None if show_all else SHOWN_ROWS))
    if check:
        with st.container(key="card_result"):
            counts = ""
            if check.got_count is not None and check.expected_count is not None:
                color = "#0b7a3b" if check.got_count == check.expected_count else "#9a4a07"
                counts = (f'<span class="small" style="color:{color};font-weight:600">{check.got_count} rows '
                          f'returned · {check.expected_count} expected</span>')
            st.html(f'<div style="display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap">'
                    f'<b>Your result</b>{counts}</div>')
            (st.success if check.correct else st.error if check.status == "error" else st.warning)(check.message)
            if check.columns:
                rows = [(r, "", "") for r in check.rows]
                status_header, missing_rows = None, 0
                same_width = check.expected_columns in (None, check.got_columns)
                if not check.correct and same_width and check.status != "wrong_order":
                    labels, missing_rows = compare_with_expected(task, check.rows)
                    rows = [(r, lab, "" if lab == "Expected" else "bad") for r, lab in zip(check.rows, labels)]
                    rows.sort(key=lambda x: x[1] == "Expected")        # rows that are not expected first
                    status_header = "Compared with expected"
                    st.html('<p class="small muted" style="margin:.3rem 0">Rows that are not expected are listed first.</p>')
                total = check.got_count or len(rows)
                show_all = total <= SHOWN_ROWS or st.toggle(f"Show all {total} rows", key=f"all_check_{task.id}")
                st.html(ui.table(check.columns, rows, status_header, None if show_all else SHOWN_ROWS))
                if missing_rows:
                    st.html(f'<p class="small muted">{missing_rows} expected row{"s are" if missing_rows != 1 else " is"} '
                            f'missing from your result.</p>')
            if check.correct:
                with st.expander("Compare with the reference solution"):
                    st.code(task.gold_sql, language="sql")


# Right: tutor ---------------------------------------------------------------------------------
def ask_hint():
    """One more hint for the last checked query (same as sitt.ui.practice, plus: a hint that the
    leak check flags is held back instead of shown)."""
    try:
        client = ui.llm_client()
    except LLMError as error:
        state["chat"].append(("error", f"Hints are not available: {error}"))
        return
    strategies = available_strategies()
    strategy = strategies.get(STRATEGY) or next(iter(strategies.values()))
    with st.spinner("Thinking about a hint …"):
        result = generate_hint(task, state["checked_sql"], check, strategy, client,
                               tuple(h["text"] for h in state["hints"]),
                               tuple(covered_by(h) for h in state["hints"]), cache=hint_cache())
    if result.error or not result.hint:
        state["chat"].append(("error", f"No hint this time: {result.error or 'empty answer'}. Please try again."))
        return
    if result.leak_suspected:
        state["chat"].append(("error", "The tutor's hint gave too much away, so it was held back. Please try again."))
        return
    hint_limit().record(profile.id, today())
    state["hints"].append(hint_entry(result))


def hint_entry(result):
    return {
        "text": result.hint, "model": result.model, "strategy": result.strategy,
        "leak": False, "leak_reason": "", "prompt": result.messages, "reply": result.raw_reply,
        "mistakes": mistake_concepts(task, state["checked_sql"]),
        "problems": query_problems(task, state["checked_sql"]),
        "sql": state["checked_sql"], "cached": result.cached,
    }


def ask_hint_ab():
    """A/B test (sitt.ab_test): both prompts write a hint, shown as Option A and B in random order.
    If only one of them gives a usable hint, it is shown as a normal hint (no vote)."""
    strategies = available_strategies()
    if any(name not in strategies for name in ab_test.STRATEGIES):
        return ask_hint()
    try:
        clients = ui.ab_clients(ab_test.STRATEGIES)
    except LLMError as error:
        state["chat"].append(("error", f"Hints are not available: {error}"))
        return
    with st.spinner("Two tutors are writing a hint …"):
        results = ab_test.generate_pair(task, state["checked_sql"], check,
                                        {n: strategies[n] for n in ab_test.STRATEGIES}, clients,
                                        state["hints"], cache=hint_cache())
    good = {name: r for name, r in results.items() if ab_test.usable(r)}
    if not good:
        leaked = any(r.leak_suspected for r in results.values())
        errors = "; ".join(r.error for r in results.values() if r.error) or "empty answer"
        state["chat"].append(("error", "The tutor's hint gave too much away, so it was held back. Please try again."
                              if leaked else f"No hint this time: {errors}. Please try again."))
        return
    hint_limit().record(profile.id, today())
    main = good.get(ab_test.STRATEGIES[0]) or next(iter(good.values()))
    entry = hint_entry(main)
    if len(good) == len(ab_test.STRATEGIES):
        entry["ab"] = {"order": ab_test.shuffled(ab_test.STRATEGIES), "choice": None,
                       "hints": {n: {"text": r.hint, "model": r.model, "cached": r.cached} for n, r in good.items()}}
    state["hints"].append(entry)


def vote(i, hint, letter, reason):
    """The student picked Option A or B of hint i: save the vote; the picked hint becomes the hint."""
    ab = hint["ab"]
    row = ab_test.vote_row(profile_id=profile.id, nickname=profile.nickname, task_id=task.id, hint_number=i,
                           student_sql=hint["sql"], ab=ab, chosen=letter, reason=reason)
    ab["saved"] = ab_test.save_vote(row)
    ab["choice"] = letter
    picked = ab["order"][0 if letter == "A" else 1]
    hint.update(text=ab["hints"][picked]["text"], strategy=picked, model=ab["hints"][picked]["model"])


def vote_pending() -> bool:
    return any(h.get("ab", {}).get("choice", "") is None for h in state["hints"])


def ab_round(i, hint):
    """An A/B round in the tutor: both hints, then the vote (or which one was picked)."""
    ab = hint["ab"]
    level = f"Hint {i} · {HINT_LEVELS[i - 1]}" if i <= len(HINT_LEVELS) else f"Hint {i}"
    st.html(f'<div class="small muted" style="margin:.2rem 0 -.2rem">{ui.h(level)}: two tutors answered. '
            'Which hint helps you more?</div>')
    for letter, name in zip("AB", ab["order"]):
        picked = ab["choice"] == letter
        bubble("hint", ab["hints"][name]["text"], f"Option {letter}" + (" · ✓ your pick" if picked else ""))
    if ab["choice"] is None:
        with st.form(key=f"vote_{task.id}_{i}", border=False):
            reason = st.text_area("Why? (optional)", key=f"why_{task.id}_{i}", height=68,
                                  placeholder="e.g. clearer, points at my mistake, doesn't give too much away …")
            a = st.form_submit_button("Option A helps more", width="stretch")   # stacked: the tutor column is narrow
            b = st.form_submit_button("Option B helps more", width="stretch")
        if a or b:
            vote(i, hint, "A" if a else "B", reason)
            st.rerun()
    else:
        st.caption(f"Thanks! You picked Option {ab['choice']}.")


def ask_question():
    question = s.get(f"ask_{task.id}", "").strip()
    if not question:
        return
    state["chat"].append(("me", question))
    try:
        reply = answer_task_question(question, task, state["sql"], state["check"], ui.llm_client())
        state["chat"].append(("bot", reply))
    except (ChatError, LLMError) as error:
        state["chat"].append(("error", str(error)))


def bubble(css, text, label="", note=""):
    head = f'<div class="eyebrow">{ui.h(label)}</div>' if label else ""
    warn = f'<div class="small" style="color:#9a4a07;font-weight:600;margin-top:.4rem">{ui.h(note)}</div>' if note else ""
    st.html(f'<div class="bubble {css}">{head}<div style="white-space:pre-line">{ui.h(text)}</div>{warn}</div>')


def testing_label(i, hint):
    """Testing: 'Hint 2 · groq-qwen · self_check · temp 0.7 · from cache', as on the testing page."""
    extras = "".join(f" · {x}" for x in (hint.get("settings"), "from cache" if hint.get("cached") else "") if x)
    return f"Hint {i} · {hint['model']} · {hint['strategy']}{extras}"


def hint_bubble_testing(title, entry):
    """Testing: one model's hint in the comparison, with time, tokens, settings and a leak warning."""
    if entry.get("error"):
        bubble("bot", entry["error"], title, note="No hint from this model")
        return
    facts = [f"{entry['seconds']:.1f} s", f"{entry['tokens']} tokens", entry.get("settings", ""),
             "from cache" if entry.get("cached") else ""]
    bubble("hint", entry["text"], " · ".join([title] + [f for f in facts if f]),
           f"⚠ Possible leak: {entry['leak_reason']}" if entry["leak"] else "")
    if testing.show_prompt:
        with st.expander(f"Prompt and reply ({title.lower()})"):
            for m in entry["prompt"]:
                st.caption(m["role"].upper())
                st.text(m["content"])
            st.caption("FULL LLM REPLY")
            st.text(entry["reply"])


with right:
    with st.container(key="card_tutor"):
        st.html('<b>Tutor</b><div class="muted small">Gives hints, never the full solution</div>')
        used = len(state["hints"])
        if check is None:
            bubble("bot", "Write your query and press Check answer. If it's not right yet, I can give you hints.")
        elif check.correct:
            bubble("bot", "Well done, that's correct!"
                   + (" And without any hints." if used == 0 else f" You used {used} hint{'s' if used != 1 else ''}."))
            gains = state.get("gains") or []
            if sum(xp for _, xp in gains):
                bubble("xp", "\n".join(f"+{xp} XP · {reason}" for reason, xp in gains if xp), "XP earned")
            elif "gains" in state:
                bubble("bot", "You solved this task before, so there is no new XP for it.")
        else:
            bubble("bot", check.message, "Automatic check")

        linked = []
        for i, hint in enumerate(state["hints"], start=1):
            if testing and "compare" in hint:          # a round of several models: shown side by side below
                answered = sum(1 for r in hint["compare"].values() if not r.get("error"))
                bubble("hint", "The hints of each model are shown side by side below.",
                       f"Hint {i} · {answered} of {len(hint['compare'])} models")
                linked.append("")
                continue
            if testing:
                bubble("hint", hint["text"], testing_label(i, hint),
                       f"⚠ Possible leak: {hint['leak_reason']}" if hint.get("leak") else "")
            elif "ab" in hint:                         # A/B test: two hints and the vote
                ab_round(i, hint)
            else:
                bubble("hint", hint["text"], f"Hint {i} · {HINT_LEVELS[i - 1]}" if i <= len(HINT_LEVELS) else f"Hint {i}")
            linked.append(hint_link(slides, {**hint, "n": i}, task, linked))   # slide or concept card
        for kind, msg in state["chat"]:
            if kind == "me":
                st.html(f'<div style="display:flex;justify-content:flex-end"><div class="bubble me">{ui.h(msg)}</div></div>')
            else:
                st.html(f'<div class="bubble bot"{" style=color:#b42318" if kind == "error" else ""}>{ui.h(msg)}</div>')

        with st.container(key="card_ladder"):
            done = check is not None and check.correct
            xp_now = ("Testing mode: no XP" if testing else "Solved" if done
                      else f"Solve now: +{solve_xp(used, bool(state.get('solution_seen')))} XP")
            st.html(f'<div style="display:flex;justify-content:space-between;gap:.4rem" class="small">'
                    f'<b>Hints used: {used} of {MAX_HINTS}</b>'
                    f'<span style="color:#9a4a07;font-weight:600">{xp_now}</span></div>'
                    '<div class="levels">' + "<br>".join(
                        f'<span class="{"used" if i < used else "open"}">{"●" if i < used else "○"} {i + 1} · '
                        f'{name}{" (used)" if i < used else ""}</span>' for i, name in enumerate(HINT_LEVELS))
                    + "</div>")
            if testing:                               # as on the testing page: no daily hint limit
                left_today = MAX_HINTS
                who = (f"{len(testing.compare_models)} models at once" if testing.compare_models
                       else testing.model_name)
                st.html(f'<div class="small muted">Asks {ui.h(who)} · {ui.h(testing.strategy.name)}</div>')
            else:
                left_today = hint_limit().left(profile.id, today())
                st.html(f'<div class="small muted">Hints left today: {left_today} of {hint_limit().per_day}</div>')
            pending = not testing and vote_pending()          # A/B test: vote before the next hint
            can_hint = check is not None and not check.correct and used < MAX_HINTS and left_today > 0 and not pending
            if st.button("Get a hint" if not used else "Next hint", width="stretch", disabled=not can_hint,
                         key=f"hint_{task.id}"):
                if testing:
                    ask_hint_testing(task, state, check, opts)   # reruns itself; an error stays visible
                else:
                    ask_hint_ab() if ab_test.enabled() else ask_hint()
                    st.rerun()
            if pending and check is not None and not check.correct:
                st.caption("Pick the hint that helps you more (above) to get the next one.")
            elif check is None:
                st.caption("Check your answer first: the hints are about your checked query.")
            elif not check.correct and used >= MAX_HINTS:
                st.caption("All hints used. Look at the rows marked 'Not expected' and try again.")
            elif not check.correct and left_today == 0:
                st.caption("You have used all your hints for today. The marks in your query still help, "
                           "and tomorrow you get new hints.")

        with st.form(key=f"ask_form_{task.id}", clear_on_submit=True, border=False):
            st.text_input("Ask about this task", key=f"ask_{task.id}", placeholder="Why do I get too many rows?")
            st.form_submit_button("Send", type="primary", on_click=ask_question)

    if testing and testing.show_prompt and state["hints"]:
        with st.container(key="card_prompt"):
            st.html('<b>Prompt of the last hint</b> <span class="muted small">(testing only)</span>')
            last = state["hints"][-1]
            for m in last["prompt"]:
                with st.expander(m["role"].upper()):
                    st.text(m["content"])
            with st.expander("Full LLM reply"):
                st.text(last["reply"])

# Testing: the hints of every compared model side by side, full width, round by round ----------
if testing and any("compare" in h for h in state["hints"]):
    models = list(dict.fromkeys(m for h in state["hints"] if "compare" in h for m in h["compare"]))
    last = state["hints"][-1]
    with st.container(key="card_compare"):
        head, again = st.columns([3, 1], vertical_alignment="center")
        head.html(f'<b>Hints per model</b> <span class="muted small">(testing only)</span>'
                  f'<div class="muted small">All models were asked at the same time with the strategy '
                  f'{ui.h(last["strategy"])}. Each model continues its own hints.</div>')
        if "compare" in last and again.button(
                f"🔁 Ask hint {len(state['hints'])} again", width="stretch", key=f"again_{task.id}",
                help="Same query, same earlier hints, current strategy and model settings. Shows how much "
                     "the hints vary (e.g. with a higher temperature). Doesn't count as a hint used."):
            ask_again_testing(task, state, opts)
        for column, model in zip(st.columns(len(models), gap="medium"), models):
            with column:
                st.html(f"<b>{ui.h(model)}</b>")
                for i, h in enumerate(state["hints"], start=1):
                    own = h.get("compare", {}).get(model)
                    if own is None:
                        continue
                    hint_bubble_testing(f"Hint {i}", own)
                    for k, extra in enumerate(h.get("again", {}).get(model, []), start=1):
                        hint_bubble_testing(f"Hint {i} · again {k}", extra)
