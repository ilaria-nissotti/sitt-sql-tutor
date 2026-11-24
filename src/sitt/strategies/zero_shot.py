"""Zero-shot: rules plus the case, no examples.

This is the baseline the other strategies are compared against. It is also
the best file to copy when you write a new strategy.
"""

from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "zero_shot"
DESCRIPTION = "Rules + the student's attempt, no examples (baseline)."

# Give the LLM the reference solution? Better diagnosis, higher leak risk.
INCLUDE_SOLUTION = True

# How much of the database schema to send: "relevant" (fewest tokens), "compact", "full" or "none".
SCHEMA = "relevant"


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_RULES},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]
