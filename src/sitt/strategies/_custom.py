"""A strategy written on the testing page instead of in a file ("custom" in the strategy list).

    strategy = custom_strategy("You are a tutor ...", include_solution=False)
    generate_hint(task, sql, check, strategy, client)

The team writes the system prompt, optionally after prewritten rules (SYSTEM_RULES or STRICT_RULES); the case (exercise, schema, query, checker result, earlier hints
and optionally the reference solution) is filled in by `describe_case`, as in zero_shot. The file
name starts with "_", so this is not loaded as a strategy of its own and the evaluation scripts
don't see it: to evaluate a custom prompt, copy it into a strategy file (see PROMPT_TESTING_GUIDE.md).
"""

from __future__ import annotations

from sitt.checker import check_query
from sitt.strategies import Strategy
from sitt.strategies._improved import STRICT_RULES
from sitt.strategies.common import SCHEMA_MODES, SYSTEM_RULES, HintContext, describe_case
from sitt.tasks import Task

NAME = "custom"
DEFAULT_CLOSING = "Write the hint now. Reply with the hint only."

# Prewritten rules that can be put in front of your own prompt.
#   SYSTEM_RULES  the standard tutor rules (common.py), used by zero_shot, few_shot, chain_of_thought, socratic
#   STRICT_RULES  SYSTEM_RULES + 3 stricter rules (_improved.py), used by the "improved" strategies
RULES = {"none": "", "SYSTEM_RULES": SYSTEM_RULES, "STRICT_RULES": STRICT_RULES}


def split_rules(prompt: str) -> tuple[str, str]:
    """(name of the prewritten rules the prompt starts with, the rest), e.g. for a copied strategy prompt."""
    for name in ("STRICT_RULES", "SYSTEM_RULES"):   # STRICT_RULES starts with SYSTEM_RULES: check it first
        if prompt.startswith(RULES[name]):
            return name, prompt[len(RULES[name]):].strip()
    return "none", prompt.strip()


def custom_strategy(system_prompt: str, closing: str = DEFAULT_CLOSING, include_solution: bool = True,
                    schema: str = "relevant", rules: str = "SYSTEM_RULES") -> Strategy:
    """A Strategy whose system prompt is `rules` + the given text; the user message is the case + `closing`."""
    if schema not in SCHEMA_MODES:
        raise ValueError(f"Unknown schema mode '{schema}'. Use one of {SCHEMA_MODES}.")
    if rules not in RULES:
        raise ValueError(f"Unknown rules '{rules}'. Use one of {list(RULES)}.")
    system = "\n\n".join(part for part in (RULES[rules], system_prompt.strip()) if part)

    def build_messages(ctx: HintContext) -> list[dict]:
        user = describe_case(ctx, include_solution=include_solution, schema=schema)
        if closing.strip():
            user += "\n\n" + closing.strip()
        messages = [{"role": "user", "content": user}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        return messages

    return Strategy(
        name=NAME,
        description="Your own prompt, written on this page.",
        build_messages=build_messages,
        extract_hint=lambda reply: reply.strip(),
        settings={"INCLUDE_SOLUTION": include_solution, "SCHEMA": schema, "RULES": rules},
        group="custom",
    )


def system_prompt_of(strategy: Strategy, task: Task, student_sql: str = "", check=None) -> str:
    """The system prompt(s) an existing strategy sends for this task, as a starting point to edit.

    Without a checked query, a placeholder query is used: most system prompts don't depend on it.
    """
    sql = student_sql or "SELECT 1"
    ctx = HintContext(task=task, student_sql=sql, check=check or check_query(task, sql))
    return "\n\n".join(m["content"] for m in strategy.build_messages(ctx) if m["role"] == "system")
