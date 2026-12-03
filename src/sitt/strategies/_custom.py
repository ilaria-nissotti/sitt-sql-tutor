"""A strategy written on the testing page instead of in a file ("custom" in the strategy list).

    strategy = custom_strategy("Ask exactly one question ...", rules="STRICT_RULES")
    generate_hint(task, sql, check, strategy, client)

The team writes the system prompt, optionally after prewritten rules (SYSTEM_RULES or STRICT_RULES).
The case is filled in by `describe_case`, as in zero_shot: the exercise, the schema of the tables it
uses, the student's query, the checker result, the earlier hints and, if chosen, the reference solution.

The schema is always "relevant": one line per table with keys, column meanings and allowed values,
only for the tables of the reference solution or the student's query (~100 tokens instead of ~420 for
the full schema, without losing anything the hint needs).

The file name starts with "_", so this is not loaded as a strategy of its own and the evaluation scripts
don't see it: to evaluate a custom prompt, copy it into a strategy file (see PROMPT_TESTING_GUIDE.md).
"""

from __future__ import annotations

from sitt.strategies import Strategy
from sitt.strategies._improved import STRICT_RULES
from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "custom"
SCHEMA = "relevant"
CLOSING = "Write the hint now. Reply with the hint only."   # keeps models from adding a preamble

# Prewritten rules that can be put in front of your own prompt.
#   SYSTEM_RULES  the standard tutor rules (common.py), used by zero_shot, few_shot, chain_of_thought, socratic
#   STRICT_RULES  SYSTEM_RULES + 3 stricter rules (_improved.py), used by the "improved" strategies
RULES = {"none": "", "SYSTEM_RULES": SYSTEM_RULES, "STRICT_RULES": STRICT_RULES}


def custom_strategy(prompt: str, rules: str = "SYSTEM_RULES", include_solution: bool = True) -> Strategy:
    """A Strategy whose system prompt is `rules` + `prompt`; the user message is the case."""
    if rules not in RULES:
        raise ValueError(f"Unknown rules '{rules}'. Use one of {list(RULES)}.")
    system = "\n\n".join(part for part in (RULES[rules], prompt.strip()) if part)

    def build_messages(ctx: HintContext) -> list[dict]:
        user = describe_case(ctx, include_solution=include_solution, schema=SCHEMA) + "\n\n" + CLOSING
        messages = [{"role": "user", "content": user}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        return messages

    return Strategy(
        name=NAME,
        description="Your own prompt, written on this page.",
        build_messages=build_messages,
        extract_hint=lambda reply: reply.strip(),
        settings={"INCLUDE_SOLUTION": include_solution, "SCHEMA": SCHEMA, "RULES": rules},
        group="custom",
    )
