"""Chain of thought ("diagnose first"): the LLM first analyses the mistake, then writes the hint.

The LLM writes its reasoning inside <diagnosis> tags and the hint inside <hint>
tags. Only the hint is shown to the student; the full reply (including the
diagnosis) is still saved in the evaluation Excel file for inspection.
"""

import re

from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "chain_of_thought"
DESCRIPTION = "LLM first diagnoses the mistake step by step (hidden), then writes the hint."

INCLUDE_SOLUTION = True

# How much of the database schema to send: "relevant" (fewest tokens), "compact", "full" or "none".
SCHEMA = "relevant"

FORMAT_INSTRUCTIONS = """\
Work in two steps.

Step 1 - inside <diagnosis>...</diagnosis>: compare the student's query with the
exercise (and the reference solution, if given). Name the concrete mistake and
the SQL concept behind it. The student never sees this part.

Step 2 - inside <hint>...</hint>: write the hint for the student, following
all the rules. It must not contain the corrected query or clause."""


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_RULES + "\n\n" + FORMAT_INSTRUCTIONS},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)},
    ]


def extract_hint(reply: str) -> str:
    """Keep only the <hint> part. If the tags are missing, drop the diagnosis and keep the rest.

    Small models (e.g. llama3.1:8b) often ignore the tags and write "Step 1 - Diagnosis ...
    Step 2 - Hint ..." headings instead; then only the text after the "Step 2" heading is kept,
    so the diagnosis (which may contain the fix) never reaches the student.
    """
    match = re.search(r"<hint>(.*?)(?:</hint>|$)", reply, re.S | re.I)
    if match:
        return match.group(1).strip()
    step2 = re.search(r"^[#*\s]*Step\s*2\b[^\n]*\n(.*)", reply, re.S | re.I | re.M)
    if step2:
        return step2.group(1).strip()
    return re.sub(r"<diagnosis>.*?</diagnosis>", "", reply, flags=re.S | re.I).strip()
