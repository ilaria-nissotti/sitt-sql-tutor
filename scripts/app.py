"""SITT testing page: try single tasks with any model and prompting strategy.

Start it from the repository root with:

    streamlit run scripts/app.py

The student app with Home, Practice, Theory and Game is scripts/sitt_app.py. This page is for the
team: the sidebar picks the task, the model and the strategy, and "Testing tools" can show the
reference solution and the prompt. With "Compare models" on, every hint is asked from several
models at the same time and their hints are shown side by side under the screen. The strategy
"custom (write your own)" lets you type the system prompt in the sidebar (not saved anywhere).
The practice screen itself is shared (sitt/ui/practice.py).
"""

from __future__ import annotations

import html
import os
import sys
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import streamlit as st  # noqa: E402  (imports after the path setup on purpose)

from sitt.database import DATABASES  # noqa: E402
from sitt.llm import load_model_configs  # noqa: E402
from sitt.slide_picker import slide_map_error, slide_picker  # noqa: E402
from sitt.strategies import available_strategies  # noqa: E402
from sitt.strategies._custom import (DEFAULT_CLOSING, RULES, custom_strategy, split_rules,  # noqa: E402
                                     system_prompt_of)
from sitt.strategies.common import SCHEMA_MODES  # noqa: E402
from sitt.tasks import load_tasks  # noqa: E402
from sitt.ui.practice import PracticeOptions, render_practice, reset_task, task_state  # noqa: E402
from sitt.ui.style import inject_css, pill, top_bar  # noqa: E402

# Preselected in the sidebar (they can still be changed there). Override without editing the code
# with the environment variables SITT_MODEL / SITT_STRATEGY, e.g. for the deployed app.
# The evaluation scripts keep the default model from config/models.toml.
DEFAULT_MODEL = os.environ.get("SITT_MODEL", "ollama-llama")
DEFAULT_STRATEGY = os.environ.get("SITT_STRATEGY", "self_check_ladder")
# Preselected under "Compare models": fast Groq models (OpenAI and Claude take 2-3 s per hint).
COMPARE_MODELS = ("groq-gpt-oss", "groq-gpt-oss-20b", "groq-qwen")

st.set_page_config(page_title="SITT · Testing", page_icon="🗄️", layout="wide")
inject_css()

CUSTOM = "custom (write your own)"
RULE_LABELS = {"none": "None (only your prompt)", "SYSTEM_RULES": "SYSTEM_RULES (standard)",
               "STRICT_RULES": "STRICT_RULES (stricter)"}


def custom_prompt_editor(task) -> object:
    """Sidebar fields for the custom strategy; returns it built from what is typed there.

    The text stays while the page is open (also across tasks); it is not saved anywhere.
    """
    with st.container(border=True):
        start = st.selectbox("Start from", list(strategies), key="custom_start",
                             index=list(strategies).index("zero_shot") if "zero_shot" in strategies else 0,
                             help="Copies this strategy's system prompt into the box below, to change it.")
        if st.button("Copy its system prompt", width="stretch"):
            state = task_state(task)
            # The strategy's prewritten rules go to the choice below, the rest into the box.
            st.session_state["custom_rules"], st.session_state["custom_system"] = split_rules(system_prompt_of(
                strategies[start], task, state["checked_sql"], state["check"]))
        st.session_state.setdefault("custom_rules", "SYSTEM_RULES")
        rules = st.radio("Prewritten rules before your prompt", list(RULES), key="custom_rules",
                         format_func=RULE_LABELS.get,
                         help="SYSTEM_RULES: the standard tutor rules (never the solution, point at the real "
                              "mistake, at most 3 sentences, no repeats). STRICT_RULES: the same plus no "
                              "corrected operator/keyword/value, only real tables and columns, no 'You're close'.")
        if RULES[rules]:
            with st.expander(f"Show {rules}"):
                st.text(RULES[rules])
        system = st.text_area("Your prompt", key="custom_system", height=260,
                              placeholder="Your own instructions, e.g. 'Ask exactly one question that points at "
                                          "the wrong part of the query.'",
                              help="Added after the prewritten rules. Both empty = no system message.")
        closing = st.text_area("End of the message", value=DEFAULT_CLOSING, key="custom_closing", height=70,
                               help="Added after the case, as the last line the model reads.")
        include_solution = st.checkbox("Give the model the reference solution", value=True,
                                       key="custom_solution",
                                       help="Helps it find the real mistake, but it may then give it away.")
        schema = st.selectbox("Database schema in the prompt", SCHEMA_MODES, key="custom_schema",
                              help="relevant = only the tables the queries use (fewest tokens)")
        st.caption("Added automatically after your prompt: exercise, schema, the student's query, "
                   "the checker result and the hints already given. Tick 'Show the prompt of the last "
                   "hint' under Testing tools to see exactly what was sent.")
    return custom_strategy(system, closing, include_solution, schema, rules)


tasks = list(load_tasks())
model_configs, default_model = load_model_configs()
strategies = available_strategies()

with st.sidebar:
    # Lecture slides: read in the browser, only numbers + concept ids reach Python (see sitt/slide_picker.py).
    st.header("Lecture slides")
    st.caption("Optional. One PDF per lecture: tasks and hints then point to your own slides.")
    slide_map = slide_picker()
    if slide_map_error():
        st.error(f"Your slides could not be used: {slide_map_error()}")

    st.header("Task")
    lecture = None
    if slide_map:
        per_lecture = {n: slide_map.tasks_for_lecture(tasks, n) for n in range(1, slide_map.lectures + 1)}
        lecture = st.selectbox(
            "Practise", [None] + [n for n, ts in per_lecture.items() if ts],
            format_func=lambda n: "All tasks" if n is None
            else f"Lecture {n} ({len(per_lecture[n])} task{'s' if len(per_lecture[n]) != 1 else ''})",
            help="Tasks that use what this lecture introduces, and nothing from later lectures. Easiest first.")
    if lecture:
        options = per_lecture[lecture]
    else:
        labels = {"practice": "Practice (SwissData)", "exam": "Exam-style (Awards)", "basics": "Starter (SwissData)"}
        source = st.radio("Task set", list(labels), horizontal=True, format_func=labels.get)
        options = [t for t in tasks if t.source == source]
    task = st.selectbox("Choose a task", options,
                        format_func=lambda t: f"{t.id} · {t.text[:55]}{'…' if len(t.text) > 55 else ''}")

    st.header("Hints")
    model_names = list(model_configs)
    preselected = DEFAULT_MODEL if DEFAULT_MODEL in model_names else default_model
    compare = st.toggle("Compare models", value=True,
                        help="Every hint is asked from several models at the same time and shown side by side.")
    compare_models: list[str] = []
    if compare:
        compare_models = st.multiselect("Models to compare", model_names,
                                        default=[m for m in COMPARE_MODELS if m in model_names],
                                        max_selections=4, help="Models come from config/models.toml")
    if compare_models:
        model_name = compare_models[0]
    else:
        model_name = st.selectbox("Model", model_names, index=model_names.index(preselected),
                                  help="Models come from config/models.toml")
    strategy_names = list(strategies) + [CUSTOM]
    strategy_name = st.selectbox("Prompting strategy", strategy_names,
                                 index=strategy_names.index(DEFAULT_STRATEGY) if DEFAULT_STRATEGY in strategy_names else 0,
                                 help=f"'{CUSTOM}' = write your own prompt here in the sidebar")
    if strategy_name == CUSTOM:
        strategy = custom_prompt_editor(task)
    else:
        strategy = strategies[strategy_name]
        st.caption(strategy.description)

    with st.expander("Testing tools"):
        show_solution = st.checkbox("Show reference solution")
        show_prompt = st.checkbox("Show the prompt of the last hint")
        if st.button("Reset this task", width="stretch"):
            reset_task(task)
            st.rerun()

top_bar(pill("Practice · testing mode"))
st.markdown(f'<p class="sitt-kicker">{html.escape(DATABASES[task.db_id].title)} · {html.escape(task.topic)}</p>'
            f'<div class="sitt-title">Task {task.id}</div>', unsafe_allow_html=True)

render_practice(task, PracticeOptions(
    slide_map=slide_map, model_name=model_name, strategy=strategy, testing=True,
    show_solution=show_solution, show_prompt=show_prompt, compare_models=tuple(compare_models)))
