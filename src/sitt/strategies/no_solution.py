"""No solution: zero_shot without the reference solution (ablation).

The model only sees the exercise, the schema, the student's query and the
checker's row comparison. It cannot leak a solution it never saw, but it has
to find the mistake on its own. Comparing it with zero_shot shows how much the
reference solution helps (or hurts) a given model.
"""

from sitt.strategies._improved import STRICT_RULES, case_without_solution, clean_plain
from sitt.strategies.common import HintContext

NAME = "no_solution"
DESCRIPTION = "zero_shot without the reference solution: can't leak it, must find the mistake alone."
GROUP = "improved"

INCLUDE_SOLUTION = False
SCHEMA = "relevant"


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES},
        {"role": "user", "content": case_without_solution(ctx, SCHEMA)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def extract_hint(reply: str) -> str:
    return clean_plain(reply)
