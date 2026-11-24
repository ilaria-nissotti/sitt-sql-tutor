"""Socratic: the hint is a guiding question instead of a statement.

The idea is that a question makes the student think, so they find the
mistake themselves, and a question is less likely to leak the solution.
"""

from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "socratic"
DESCRIPTION = "Hint is phrased as 1-2 guiding questions that lead the student to the mistake."

INCLUDE_SOLUTION = True

# How much of the database schema to send: "relevant" (fewest tokens), "compact", "full" or "none".
SCHEMA = "relevant"

STYLE = """\
Style: answer ONLY with one or two guiding questions (no statements, no
explanations). The questions should make the student look at the part of
their query that is wrong and think about what it does."""


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_RULES + "\n\n" + STYLE},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\nWrite your guiding question(s) now. Reply with the question(s) only."},
    ]
