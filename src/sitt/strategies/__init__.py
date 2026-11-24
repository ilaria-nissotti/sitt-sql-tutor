"""Prompting strategies: one Python file per strategy.

Every file in this folder (except `common.py` and files starting with "_")
is a strategy and is found automatically. A strategy file defines:

    NAME = "zero_shot"                       # name used on the command line
    DESCRIPTION = "One sentence ..."         # shown by `python run_eval.py --list`

    def build_messages(ctx: HintContext) -> list[dict]:
        '''Return the chat messages to send to the LLM.'''

    def extract_hint(reply: str) -> str:     # optional
        '''Turn the LLM's reply into the hint shown to the student.'''

To add a strategy: copy `zero_shot.py`, rename it, change NAME, DESCRIPTION and
the prompt. Nothing else needs to change.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from typing import Callable

from sitt.strategies.common import HintContext

_NOT_STRATEGIES = {"common"}


@dataclass(frozen=True)
class Strategy:
    """A loaded strategy module."""

    name: str
    description: str
    build_messages: Callable[[HintContext], list[dict]]
    extract_hint: Callable[[str], str]
    settings: dict                     # the file's UPPERCASE settings, e.g. INCLUDE_SOLUTION, SCHEMA


def _identity(reply: str) -> str:
    return reply.strip()


def _settings(module) -> dict:
    """Short UPPERCASE switches of a strategy file (e.g. INCLUDE_SOLUTION, SCHEMA), for the results file.

    Long texts such as prompts are left out.
    """
    return {k: v for k, v in vars(module).items()
            if k.isupper() and k not in ("NAME", "DESCRIPTION")
            and isinstance(v, (bool, int, float, str)) and len(str(v)) <= 40}


def _load(module_name: str) -> Strategy:
    module = importlib.import_module(f"{__name__}.{module_name}")
    for required in ("NAME", "build_messages"):
        if not hasattr(module, required):
            raise AttributeError(f"Strategy file {module_name}.py must define {required}.")
    return Strategy(
        name=module.NAME,
        description=getattr(module, "DESCRIPTION", ""),
        build_messages=module.build_messages,
        extract_hint=getattr(module, "extract_hint", _identity),
        settings=_settings(module),
    )


def available_strategies() -> dict[str, Strategy]:
    """{name: Strategy} for every strategy file in this folder, sorted by name."""
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_") or info.name in _NOT_STRATEGIES:
            continue
        strategy = _load(info.name)
        if strategy.name in found:
            raise ValueError(f"Two strategies are called '{strategy.name}'.")
        found[strategy.name] = strategy
    return dict(sorted(found.items()))


def get_strategy(name: str) -> Strategy:
    """Look up one strategy by NAME."""
    strategies = available_strategies()
    if name not in strategies:
        raise KeyError(f"Unknown strategy '{name}'. Available: {', '.join(strategies)}")
    return strategies[name]


__all__ = ["HintContext", "Strategy", "available_strategies", "get_strategy"]
