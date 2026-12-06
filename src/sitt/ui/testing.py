"""Testing controls for the team: model, strategy (or a custom prompt), model settings, compare models.

Used by both apps, so they offer exactly the same choices:
- scripts/app.py, the testing page;
- app/main.py, the student app in the full design, when "Testing mode" is on in its sidebar.

`testing_sidebar()` draws the controls (call it inside `with st.sidebar:`) and returns a TestingChoice.
The design app keeps the choice in the session (`remember` / `testing_choice`) so its screens can use
it: the practice screen then asks hints like the testing page does (sitt.ui.practice, testing=True).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import streamlit as st

from sitt.llm import load_model_configs, model_names
from sitt.strategies import available_strategies
from sitt.strategies._custom import RULES, custom_strategy
from sitt.ui.practice import PracticeOptions, settings_label

# Preselected in the sidebar (they can still be changed there). Override without editing the code
# with the environment variables SITT_MODEL / SITT_STRATEGY, e.g. for the deployed app.
# The evaluation scripts keep the default model from config/models.toml.
DEFAULT_MODEL = (model_names(os.environ.get("SITT_MODEL", "")) or ["ollama-llama"])[0]   # the first, if several
DEFAULT_STRATEGY = os.environ.get("SITT_STRATEGY", "self_check_ladder")
# Preselected under "Compare models": fast Groq models (OpenAI and Claude take 2-3 s per hint).
COMPARE_MODELS = ("groq-gpt-oss", "groq-gpt-oss-20b", "groq-qwen")

CUSTOM = "custom (write your own)"
RULE_LABELS = {"none": "None (only your prompt)", "SYSTEM_RULES": "SYSTEM_RULES (standard)",
               "STRICT_RULES": "STRICT_RULES (stricter)"}

# Model settings that can override config/models.toml:
# (key, label, min, max, step, start value when ticked, help). "verbosity" is left out: Groq rejects it.
SETTINGS = [
    ("temperature", "Temperature", 0.0, 2.0, 0.05, 0.2,
     "0 = (nearly) the same hint every time; higher = more varied wording, more risk of mistakes."),
    ("top_p", "Top P", 0.0, 1.0, 0.05, 1.0,
     "Only pick from the most likely words that add up to this share. Similar effect to temperature: "
     "change one of the two, not both."),
    ("max_tokens", "Maximum length (tokens)", 50, 4000, 50, 800,
     "Upper limit for the reply. gpt-oss's hidden reasoning counts too: too low = empty or cut-off hint."),
    ("frequency_penalty", "Frequency penalty", -2.0, 2.0, 0.1, 0.0,
     ">0 = less likely to repeat the same words often (mostly matters for long texts)."),
    ("presence_penalty", "Presence penalty", -2.0, 2.0, 0.1, 0.0,
     ">0 = less likely to use a word again at all, nudges towards new words and topics."),
    ("seed", "Seed", 0, 2**31 - 1, 1, 1,
     "Same seed + same input = (mostly) the same hint: use it to make a run repeatable."),
]
REASONING = ["low", "medium", "high", "none"]

_SESSION_KEY = "_sitt_testing"


@dataclass
class TestingChoice:
    """What the testing controls are set to."""
    model_name: str
    strategy: object                       # a loaded Strategy, or the custom one
    compare_models: tuple[str, ...] = ()   # empty = one model (model_name)
    model_settings: tuple = ()             # ((key, value), ...) overriding config/models.toml
    show_solution: bool = False
    show_prompt: bool = False

    def practice_options(self, slide_map=None) -> PracticeOptions:
        """Options for sitt.ui.practice, as the testing page uses them: no XP, no hint cache, no daily limit."""
        return PracticeOptions(slide_map=slide_map, model_name=self.model_name, strategy=self.strategy,
                               testing=True, show_solution=self.show_solution, show_prompt=self.show_prompt,
                               compare_models=self.compare_models, model_settings=self.model_settings)


def custom_prompt_editor() -> object:
    """Sidebar fields for the custom strategy; returns it built from what is typed there.

    The text stays while the page is open (also across tasks); it is not saved anywhere.
    """
    with st.container(border=True):
        st.session_state.setdefault("custom_rules", "SYSTEM_RULES")
        rules = st.radio("Prewritten rules before your prompt", list(RULES), key="custom_rules",
                         format_func=RULE_LABELS.get,
                         help="SYSTEM_RULES: the standard tutor rules (never the solution, point at the real "
                              "mistake, at most 3 sentences, no repeats). STRICT_RULES: the same plus no "
                              "corrected operator/keyword/value, only real tables and columns, no 'You're close'.")
        if RULES[rules]:
            with st.expander(f"Show {rules}"):
                st.text(RULES[rules])
        prompt = st.text_area("Your prompt", key="custom_system", height=260,
                              placeholder="Your own instructions, e.g. 'Ask exactly one question that points at "
                                          "the wrong part of the query.'",
                              help="Added after the prewritten rules. Both empty = no system message.")
        include_solution = st.checkbox("Give the model the reference solution", value=True,
                                       key="custom_solution",
                                       help="Helps it find the real mistake, but it may then give it away.")
        st.caption("Added automatically after your prompt: the exercise, the tables it uses (keys, column "
                   "meanings, allowed values), the student's query, the checker result, the hints already "
                   "given and 'Reply with the hint only'. Tick 'Show the prompt of the last hint' under "
                   "Testing tools to see exactly what was sent.")
    return custom_strategy(prompt, rules, include_solution)


def model_settings_now() -> tuple:
    """The overrides as set in the sidebar, as ((key, value), ...): only the ticked settings."""
    chosen = [(key, st.session_state.get(f"setting_{key}", start))
              for key, _, _, _, _, start, _ in SETTINGS if st.session_state.get(f"use_{key}")]
    if st.session_state.get("use_reasoning_effort"):
        chosen.append(("reasoning_effort", st.session_state.get("setting_reasoning_effort", REASONING[0])))
    return tuple(chosen)


def model_settings_editor(models: list[str], model_configs: dict) -> tuple:
    """A checkbox per setting; ticked = a slider to change it. Returns the overrides."""
    if st.button("Reset to the models' own settings", width="stretch"):
        for key, *_ in SETTINGS + [("reasoning_effort",)]:
            st.session_state[f"use_{key}"] = False
    own = "; ".join(f"{m}: temp {model_configs[m].temperature}, max {model_configs[m].max_tokens}"
                    + (f", reasoning {model_configs[m].reasoning_effort}" if model_configs[m].reasoning_effort else "")
                    for m in models if m in model_configs)
    st.caption(f"Tick a setting to change it for all models at once. Not ticked = the model's own setting "
               f"from config/models.toml ({own}).")
    for key, label, low, high, step, start, help_text in SETTINGS:
        if not st.checkbox(label, key=f"use_{key}", help=help_text):
            continue
        st.session_state.setdefault(f"setting_{key}", start)
        if key == "seed":
            st.number_input(label, min_value=low, max_value=high, step=step, key=f"setting_{key}",
                            label_visibility="collapsed")
        else:
            st.slider(label, min_value=low, max_value=high, step=step, key=f"setting_{key}",
                      label_visibility="collapsed")
    if st.checkbox("Reasoning effort", key="use_reasoning_effort",
                   help="How long the model thinks before answering (more tokens, more time). gpt-oss: low, "
                        "medium or high; 'none' only works for qwen."):
        st.session_state.setdefault("setting_reasoning_effort", REASONING[0])
        st.radio("Reasoning effort", REASONING, key="setting_reasoning_effort", horizontal=True,
                 label_visibility="collapsed")
    return model_settings_now()


def testing_sidebar(reset=None) -> TestingChoice:
    """The "Hints", "Model settings" and "Testing tools" parts of the sidebar.

    `reset`: called by the "Reset this task" button under Testing tools (no button when None).
    """
    model_configs, default_model = load_model_configs()
    strategies = available_strategies()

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
        strategy = custom_prompt_editor()
    else:
        strategy = strategies[strategy_name]
        st.caption(strategy.description)

    # A fixed title: a title that changes makes Streamlit redraw the section closed after every change.
    with st.expander("Model settings"):
        model_settings = model_settings_editor(compare_models or [model_name], model_configs)
    st.caption(f"Model settings: {settings_label(model_settings)}" if model_settings
               else "Model settings: the models' own")

    with st.expander("Testing tools"):
        show_solution = st.checkbox("Show reference solution")
        show_prompt = st.checkbox("Show the prompt of the last hint")
        if reset is not None and st.button("Reset this task", width="stretch"):
            reset()
            st.rerun()

    return TestingChoice(model_name=model_name, strategy=strategy, compare_models=tuple(compare_models),
                         model_settings=model_settings, show_solution=show_solution, show_prompt=show_prompt)


def remember(choice: TestingChoice | None) -> None:
    """Keep this run's choice for the screens (None = testing mode is off)."""
    st.session_state[_SESSION_KEY] = choice


def testing_choice() -> TestingChoice | None:
    """The testing choice of this run, or None when testing mode is off."""
    return st.session_state.get(_SESSION_KEY)
