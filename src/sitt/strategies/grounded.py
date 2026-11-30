"""Grounded: the hint must start by quoting the wrong part of the student's own query.

Small models often blame things that are not in the query at all (an alias
that doesn't exist, a self-join that isn't there). Forcing the model to first
copy the exact part of the student's query it is talking about keeps it
anchored to the real query, and the student sees exactly where to look.

Same information as zero_shot (incl. the reference solution); only the
output format and the rules change, so the effect of the format can be measured.
"""

from sitt.strategies._improved import STRICT_RULES, grounded_hint
from sitt.strategies.common import HintContext, describe_case

NAME = "grounded"
DESCRIPTION = "Same input as zero_shot, but the hint must quote the wrong part of the student's query first."
GROUP = "improved"

INCLUDE_SOLUTION = True
SCHEMA = "relevant"

FORMAT = """\
Answer in exactly this format:
<quote>the shortest part of the STUDENT'S query that contains the mistake, copied exactly</quote>
<hint>1-2 sentences: what this part does wrong, then one guiding question. No corrected code.</hint>"""


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES + "\n\n" + FORMAT},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\nAnswer now in the <quote>/<hint> format."},
    ]


def extract_hint(reply: str) -> str:
    return grounded_hint(reply)
