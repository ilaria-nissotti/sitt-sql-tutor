"""Diff-guided: code finds the mistake, the LLM only turns it into a hint.

Before the LLM is called, `sitt.diagnosis` compares the student's query with
the reference clause by clause and applies rules for typical mistakes (integer
division, aggregate in WHERE, LIMIT with ties, ...). The LLM gets these
findings instead of the full reference solution, so it doesn't have to find
the bug itself, and has no complete solution it could leak.
"""

from sitt.strategies._improved import STRICT_RULES, analysis_block, case_without_solution, clean_plain
from sitt.strategies.common import HintContext

NAME = "diff_guided"
DESCRIPTION = "Code diagnoses the mistake (clause diff + rules); the LLM only rewords it as a hint."
GROUP = "improved"

INCLUDE_SOLUTION = False        # the model sees the differing fragments, not the full solution
SCHEMA = "relevant"

INSTRUCTIONS = """\
An automatic analysis below already found what is wrong. Trust it: base your hint on the
FIRST finding (and the second only if it is closely related). Do not mention problems that
are not in the analysis. Never copy a "reference part" into the hint: it is the fix."""


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES + "\n\n" + INSTRUCTIONS},
        {"role": "user", "content": case_without_solution(ctx, SCHEMA) + "\n\n"
                                    + analysis_block(ctx, show_reference=True)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def extract_hint(reply: str) -> str:
    return clean_plain(reply)
