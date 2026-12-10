"""Shared look for every SITT screen: CSS, top bar, tables, small helpers.

The data (tasks, units, progress, hints, slides) comes from the sitt package; see
sitt.ui.student for the student's summary and sitt.ui.practice for the practice helpers.
"""

from html import escape

import streamlit as st

from sitt.ui.student import MODELS, summary
from sitt.ui.testing import testing_choice

UZH_BLUE = "#0028a5"   # UZH corporate blue: logo, buttons, highlights

CSS = """
<style>
#MainMenu, footer {display: none;}
/* The header stays: it holds the button that opens the sidebar (lecture slides). */
header[data-testid="stHeader"] {background: transparent;}
/* The invisible header lies over the top bar and swallowed clicks on its upper half: let clicks
   through it, except on the arrow that opens the sidebar. */
header[data-testid="stHeader"], header[data-testid="stHeader"] [data-testid="stToolbar"] {pointer-events: none;}
header[data-testid="stHeader"] [data-testid="stExpandSidebarButton"] {pointer-events: auto;}
/* The arrow that opens the sidebar sits a little higher, above the SITT logo instead of on it. */
[data-testid="stExpandSidebarButton"] {transform: translateY(-12px);}
/* Streamlit only shows the arrow that closes the sidebar on hover; keep it visible so it is easy to find. */
[data-testid="stSidebarCollapseButton"] {visibility: visible !important; display: block !important;}
/* The arrow that closes the sidebar sits exactly where the arrow that opened it was (top left), so the
   sidebar can be closed again without moving the mouse. */
[data-testid="stSidebarHeader"] {justify-content: flex-start;}
[data-testid="stSidebarCollapseButton"] {margin-left: -4px; transform: translateY(-12px);}
.block-container {padding: 2.6rem 1.5rem 3rem 1.5rem; max-width: 100%;}
div[class*="st-key-card"] {background:#fff; border:1px solid #e3e6ec; border-radius:12px; padding:1rem 1.1rem;}
/* Top bar: one flexible row that wraps instead of cutting text off */
.st-key-topbar {border-bottom: 1px solid #e3e6ec; padding-bottom: .6rem; margin-bottom: .6rem; flex-wrap: wrap;
  row-gap: .3rem;}
.st-key-topnav {flex-wrap: wrap;}
.st-key-topbar > div:has(> .st-key-toppills) {margin-left: auto;}
.st-key-topbar [data-testid="stPageLink"] a {border-radius: 8px; padding: .25rem .8rem; white-space: nowrap;}
.st-key-topbar [data-testid="stPageLink"] p {white-space: nowrap; overflow: visible; text-overflow: clip;}
.st-key-topbar [data-testid="stPageLink"] a[aria-current="page"] {background: #e6eaf6;}
.st-key-topbar [data-testid="stPageLink"] a[aria-current="page"] p {color: #0028a5; font-weight: 600;}
.logo {display:flex; align-items:center; gap:.5rem; font-weight:800; font-size:1.35rem; color:#0028a5;}
.logo span.box {background:#0028a5 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='2' stroke-linecap='round'%3E%3Cellipse cx='12' cy='5' rx='8' ry='3'/%3E%3Cpath d='M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5'/%3E%3Cpath d='M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'/%3E%3C/svg%3E") center / 18px no-repeat; color:#fff; border-radius:8px; width:34px; height:34px;
  display:inline-flex; align-items:center; justify-content:center; font-size:1.05rem;}
.pills {display:flex; gap:.5rem; justify-content:flex-end; align-items:center; height:100%;}
.pill {border-radius:999px; padding:.3rem .8rem; font-size:.85rem; font-weight:600; background:#eef0f4; white-space:nowrap;}
.pill.fire {background:#fdecd9; color:#9a4a07;}
.eyebrow {font-size:.72rem; letter-spacing:.06em; text-transform:uppercase; color:#6b7280; font-weight:600;}
.muted {color:#6b7280; font-size:.88rem;}
.small {font-size:.85rem;}
.tag {display:inline-block; border-radius:999px; padding:.05rem .55rem; font-size:.72rem; font-weight:600; white-space:nowrap;}
.tag.done {background:#0028a5; color:#fff;}
.tag.prog {border:1px solid #0028a5; color:#0028a5;}
.tag.open {color:#6b7280;}
.bar {height:6px; background:#e5e7eb; border-radius:99px; overflow:hidden; margin:.5rem 0;}
.bar > div {height:100%; background:#0028a5;}
.hero {background:#13171f; color:#fff; border-radius:12px; padding:1.4rem 1.5rem;}
.hero h2 {color:#fff; margin:.2rem 0 .5rem 0; padding:0;}
table.t {border-collapse:collapse; width:100%; font-size:.86rem;}
table.t th {text-align:left; background:#eef0f4; padding:.45rem .6rem; font-weight:600;}
table.t td {padding:.45rem .6rem; border-top:1px solid #eceef2;}
table.t tr.bad td {background:#fdf1e6;}
table.t tr.bad td.st {color:#9a4a07; font-weight:600;}
table.t tr.gone td {color:#9ca3af; text-decoration:line-through;}
table.t tr.gone td.st {color:#9a4a07; text-decoration:line-through;}
table.t tr.keep td {background:#eef1fa;}
.code {background:#13171f; color:#e5e7eb; border-radius:10px; padding:.7rem .2rem; font-family:monospace; font-size:.86rem;}
.code .ln {display:flex; gap:.8rem; padding:.15rem .8rem;}
.code .ln.on {background:#1e3a8a;}
.code .no {color:#6b7280; width:1.6rem; text-align:right;}
.code .txt {flex:1; white-space:pre;}
.code .run {color:#9ca3af; font-size:.75rem;}
.step {border:1px solid #e3e6ec; border-radius:10px; padding:.7rem .8rem; background:#fff; height:100%;}
.step.on {border:2px solid #0028a5; background:#f2f5fd;}
.step.dark {background:#0028a5; color:#fff; border-color:#0028a5;}
.step.dark .eyebrow, .step.dark .muted {color:#dbe3ff;}
.step .mono {font-family:monospace; font-size:.85rem;}
.step .big {font-size:1.15rem; font-weight:700; margin:.35rem 0;}
.bubble {border-radius:12px; padding:.7rem .9rem; margin:.4rem 0; font-size:.9rem;}
.bubble.bot {background:#eef0f4;}
.bubble.me {background:#0028a5; color:#fff; margin-left:2.5rem;}
.bubble.hint {background:#eef0f4; border-left:3px solid #0028a5;}
.bubble pre {background:#13171f; color:#e5e7eb; padding:.5rem; border-radius:6px; margin:.4rem 0 0 0;}
.chip {display:inline-block; border:1px solid #d1d5db; border-radius:8px; padding:.2rem .55rem; margin:.15rem;
  font-family:monospace; font-size:.8rem; background:#fff;}
.chip.on {border:2px solid #0028a5;}
.unitbox {border:1px solid #d1d5db; border-radius:8px; padding:.4rem .5rem; font-size:.75rem; min-height:4.2rem; background:#fff;}
.unitbox.done {background:#0028a5; color:#fff; border-color:#0028a5;}
.unitbox.here {background:#e6eaf6; border:2px solid #0028a5;}
.unitbox.ask {background:#fdf1e6; border:2px dashed #c2610c;}
.stat {display:flex; gap:.8rem; align-items:center;}
.stat .ic {width:42px; height:42px; border-radius:10px; background:#e6eaf6; display:flex; align-items:center;
  justify-content:center; font-size:1.2rem;}
.stat .val {font-size:1.45rem; font-weight:700; line-height:1.2;}
.badge {display:flex; gap:.7rem; align-items:center; border:1px solid #e3e6ec; border-radius:10px; padding:.7rem; height:100%;}
.badge .ic {width:40px; height:40px; border-radius:8px; display:flex; align-items:center; justify-content:center;
  border:1.5px dashed #9ca3af; flex-shrink:0;}
.badge.earned .ic {border:none; background:#0028a5; color:#fff;}
.badge.fire .ic {border:none; background:#ea6a0c; color:#fff;}
.lb {display:flex; align-items:center; gap:.7rem; padding:.55rem .6rem; border-top:1px solid #eceef2;}
.lb.me {background:#e6eaf6; border-radius:8px; font-weight:700;}
.lb .rk {width:24px; height:24px; border-radius:99px; border:1px solid #d1d5db; display:flex; align-items:center;
  justify-content:center; font-size:.75rem;}
.lb .xp {margin-left:auto; font-weight:600;}
.slidecard {border:1px solid #e3e6ec; border-radius:10px; padding:.7rem; margin-bottom:.6rem;}
.slidecard pre {background:#13171f; color:#e5e7eb; padding:.5rem; border-radius:6px; font-size:.75rem;}
.st-key-editor {background:#13171f; border-radius:12px; padding:.6rem .8rem .8rem .8rem;}
.st-key-editor .eyebrow {color:#9ca3af;}
/* Pieces drawn by sitt.ui.practice (expected result, slide links), in our colours */
.sitt-muted {color:#6b7280; font-size:.85rem;}
.sitt-expect {background:#f6f7fb; border-left:3px solid #0028a5; border-radius:6px; padding:.5rem .7rem;
  margin:.6rem 0; font-size:.88rem;}
.sitt-expect-table {border-collapse:collapse; margin:.4rem 0; font-family:ui-monospace, Consolas, monospace;
  font-size:.74rem; width:100%; table-layout:fixed;}
.sitt-expect-table th, .sitt-expect-table td {border:1px solid #e1e4ea; padding:.15rem .35rem; text-align:left;
  overflow-wrap:anywhere; vertical-align:top;}
.sitt-expect-table th {background:#eceff6;}
.sitt-more {color:#6b7280; font-style:italic;}
.levels {font-size:.85rem; line-height:1.8; margin:.3rem 0 .5rem 0;}
.levels .used {color:#0028a5;}
.levels .open {color:#6b7280;}
.bubble.xp {background:#e9f6ee;}
.week {display:flex; justify-content:space-between; margin:.7rem 0;}

/* Tables fit their card: long values wrap. Sideways scrolling is only a last resort
   for a single word that is wider than the whole card. */
.tw {overflow-x:auto; max-width:100%;}
table.t td, table.t th {white-space:normal; overflow-wrap:break-word; vertical-align:top;}
.schemagrid {display:grid; grid-template-columns:repeat(auto-fill, minmax(190px, 1fr)); gap:.6rem; margin-top:.6rem;}
.schemacard {border:1px solid #e3e6ec; border-radius:8px; font-family:monospace; font-size:.8rem; overflow:hidden;}
.schemahead {background:#eef0f4; padding:.35rem .6rem; font-weight:600;}
.code {overflow-x:auto;}
.code .ln {min-width:max-content;}
.unitgrid {display:grid; grid-template-columns:repeat(auto-fill, minmax(88px, 1fr)); gap:.35rem; margin-top:.6rem;}
.badgegrid {display:grid; grid-template-columns:repeat(auto-fill, minmax(210px, 1fr)); gap:.6rem; margin-top:.7rem;}
.stepgrid {display:grid; grid-template-columns:repeat(auto-fit, minmax(110px, 1fr)); gap:.5rem; margin:.6rem 0;}

/* Feedback round 1 -------------------------------------------------------------------------- */
/* Bigger Practice / Theory / Game links: easier to hit, also on a touch screen */
.st-key-topbar [data-testid="stPageLink"] a {padding: .5rem 1.15rem; min-height: 42px; display: flex; align-items: center;}
.st-key-topbar [data-testid="stPageLink"] p {font-size: 1rem;}
.st-key-topbar [data-testid="stPageLink"] a:hover {background: #eef1fa;}
/* Home, learning path: the "Practice" button in a light blue */
[class*="st-key-open_"] button {background: #e6eaf6; color: #0028a5; border: none; font-weight: 600;}
[class*="st-key-open_"] button:hover {background: #d4dcf3; color: #0028a5;}
/* Theory, topics: left-aligned */
[class*="st-key-topic_"] button {justify-content: flex-start; text-align: left;}
[class*="st-key-topic_"] button > div, [class*="st-key-topic_"] button p {justify-content: flex-start; text-align: left;}
/* Less scrolling on small laptops: tighter page top, cards and headings */
.block-container {padding-top: 2rem;}
div[class*="st-key-card"] {padding: .8rem 1rem;}
h2 {padding-top: .1rem !important; padding-bottom: .3rem !important;}
.st-key-cols3 {margin-top: -.4rem;}
/* Practice: the schema under the task is narrow, so its cards are small, two side by side */
.st-key-card_schema .schemagrid {grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: .35rem; margin-top: .35rem;}
.st-key-card_schema .schemacard {font-size: .68rem; line-height: 1.3;}
.st-key-card_schema .schemahead {padding: .15rem .4rem;}
.schemacol {padding: 0 .4rem; overflow-wrap: anywhere;}
.schemacol .ref {color: #0028a5; font-size: 1em;}

/* Tablet: the 3-column Practice and Theory layouts become 2 rows (side panel moves below) */
@media (max-width: 1100px) {
  .st-key-cols3 > div > [data-testid="stHorizontalBlock"],
  .st-key-cols3 > [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
  .st-key-cols3 [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child:nth-child(3) {
    flex: 1 1 100% !important; width: 100% !important; min-width: 100%;}
}

/* Phone */
@media (max-width: 640px) {
  .block-container {padding: .6rem .7rem 2rem .7rem;}
  .st-key-topbar > div:has(> .st-key-topnav) {order: 3; flex: 1 1 100%; width: 100%;}
  .st-key-topnav {width: 100%; justify-content: space-between; gap: 0; flex-wrap: nowrap;}
  .st-key-topbar [data-testid="stPageLink"] a {padding: .25rem .55rem;}
  .pill {padding: .25rem .6rem; font-size: .8rem;}
  .pill .long {display: none;}
  .logo {font-size: 1.15rem;}
  .logo span.box {width: 30px; height: 30px;}
  h2 {font-size: 1.45rem !important;}
  .hero {padding: 1rem;}
  div[class*="st-key-card"] {padding: .8rem;}
  .unitgrid {grid-template-columns: repeat(auto-fill, minmax(76px, 1fr));}
  .bubble.me {margin-left: 1rem;}
  .schemagrid {grid-template-columns: 1fr;}   /* phones: schema cards stack */
  /* phones: each table row becomes a small card, so wide tables never scroll sideways */
  table.t thead {display: none;}
  table.t, table.t tbody, table.t tr, table.t td {display: block; width: 100%;}
  table.t tr {border: 1px solid #e3e6ec; border-radius: 8px; margin-bottom: .45rem; padding: .25rem 0;}
  table.t td {border-top: none; padding: .12rem .6rem; display: flex; gap: .6rem;}
  table.t td::before {content: attr(data-label); flex: 0 0 42%; color: #6b7280; font-size: .78rem;
    overflow-wrap: anywhere;}
  table.t td:empty, table.t td.st:empty {display: none;}
}
</style>
"""


def setup_page():
    # The sidebar (lecture slides) starts closed, so the screens get the full width of the design.
    st.set_page_config(page_title="SITT · SQL tutor", page_icon="🗄️", layout="wide",
                       initial_sidebar_state="collapsed")
    st.html(CSS)


def top_bar():
    """Logo, navigation and streak/XP in one row that wraps instead of cutting text off.

    Wide screens: logo · links · pills on one line. Phones: logo and pills on
    the first line, the links as a full-width row below (see CSS).
    """
    with st.container(key="topbar", horizontal=True, vertical_alignment="center", gap="small"):
        with st.container(key="toplogo", width="content"):
            st.html('<div class="logo"><span class="box"></span>SITT</div>')
        with st.container(key="topnav", horizontal=True, width="content", gap="small"):
            for path, label in (("views/home.py", "Home"), ("views/practice.py", "Practice"),
                                ("views/theory.py", "Theory"), ("views/game.py", "Game")):
                st.page_link(path, label=label, width="content")
            # Today's goals to tick off, and Sitti asking for the goals for next session (app/sitti.py).
            import sitti
            if st.button("My goals", key="my_goals"):
                sitti.my_goals()
            if st.button("Wrap up", key="session_review", type="primary"):
                sitti.session_review()
        with st.container(key="toppills", width="content"):
            s = summary()
            testing = '<span class="pill">Testing mode</span>' if testing_choice() else ""
            st.html(f'<div class="pills">{testing}<span class="pill fire">🔥 {s.streak}'
                    f'<span class="long">-day streak</span></span>'
                    f'<span class="pill">{s.xp_total:,} XP</span></div>')


def h(text):
    return escape(str(text))


def bar(done, total):
    pct = 0 if not total else round(100 * done / total)
    return f'<div class="bar"><div style="width:{pct}%"></div></div>'


def table(columns, rows, status_header=None, max_rows=None):
    """rows: list of (values, status_text, css_class)."""
    head = "".join(f"<th>{h(c)}</th>" for c in columns)
    if status_header:
        head += f"<th>{h(status_header)}</th>"
    body = ""
    for values, status, cls in rows[:max_rows]:
        # data-label lets phones show each row as a card of "column: value" lines
        cells = "".join(f'<td data-label="{h(c)}">{h("NULL" if v is None else v)}</td>'
                        for c, v in zip(columns, values))
        if status_header:
            cells += f'<td class="st" data-label="{h(status_header)}">{h(status)}</td>'
        body += f'<tr class="{cls}">{cells}</tr>'
    return f'<div class="tw"><table class="t"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def code_block(sql, active_lines=(), run_labels=None):
    """Dark code view with line numbers; active lines are highlighted."""
    out = ""
    for no, line in enumerate(sql.splitlines(), start=1):
        on = no in active_lines
        run = (run_labels or {}).get(no, "")
        out += (f'<div class="ln{" on" if on else ""}"><span class="no">{">" if on else ""} {no}</span>'
                f'<span class="txt">{h(line)}</span><span class="run">{h(run)}</span></div>')
    return f'<div class="code">{out}</div>'


def empty(text):
    """Placeholder for a screen part that has no content yet."""
    st.html(f'<div class="small muted" style="padding:.6rem 0">{h(text)}</div>')


@st.cache_resource(show_spinner=False)
def _student_client(names: tuple):
    from sitt.llm import FallbackClient
    return FallbackClient(list(names))


@st.cache_resource(show_spinner=False)
def _ab_client(names: tuple, strategy: str):
    from sitt.llm import FallbackClient
    return FallbackClient(list(names))


def ab_clients(strategies) -> dict:
    """A/B test (sitt.ab_test): one client per strategy, since both hints are asked at the same time."""
    return {name: _ab_client(tuple(MODELS), name) for name in strategies}


def llm_client():
    """The model(s) that write hints and chat answers (SITT_MODEL, see sitt.ui.student): with several
    models listed, the next one answers when one fails (sitt.llm.FallbackClient).
    In testing mode: the model and model settings chosen in the sidebar (the first one when comparing).
    Raises sitt.llm.LLMError, e.g. when an API key is missing."""
    from sitt.ui.practice import get_client
    choice = testing_choice()
    if choice:
        return get_client(choice.model_name, choice.model_settings)
    return _student_client(tuple(MODELS))


def open_practice(unit_id, task_id=None):
    """Go to Practice at a unit (and task). The keys are the ones sitt's own pages use too."""
    from sitt.ui.student import all_tasks
    from sitt.units import tasks_in
    unit_tasks = tasks_in(unit_id, all_tasks())
    if not unit_tasks:
        return
    st.session_state["practice_unit"] = unit_id
    st.session_state["practice_task"] = task_id or unit_tasks[0].id
    st.switch_page("views/practice.py")


def open_theory(unit_id):
    st.session_state["theory_unit"] = unit_id
    st.switch_page("views/theory.py")


def status_tag(status):
    """'Mastered' / 'In progress' / 'Not started' / 'No tasks yet' as a small tag."""
    css = {"Mastered": "done", "In progress": "prog"}.get(status, "open")
    return f'<span class="tag {css}">{h(status)}</span>'
