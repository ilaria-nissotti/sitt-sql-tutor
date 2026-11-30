"""Combined: all improvements together.

1. Code-based analysis of the mistake (sitt.diagnosis).
2. Call 1 turns it into a diagnosis in words (sees the reference solution).
3. Call 2 writes a grounded hint (quote + explanation + question) WITHOUT the solution.
4. The hint is checked with code; if it fails, call 2 is repeated with the reason (max 2 retries).

The most expensive strategy (2-4 LLM calls per hint). Compare it with the single
techniques to see which ingredient actually makes the difference.
"""

from sitt.strategies import two_step
from sitt.strategies._improved import (STRICT_RULES, case_without_solution, complete_checked,
                                       grounded_hint)
from sitt.strategies.common import HintContext

NAME = "combined"
DESCRIPTION = "Code analysis -> LLM diagnosis -> grounded hint without solution -> checked & retried."
GROUP = "improved"

INCLUDE_SOLUTION = True         # diagnosis call only
SCHEMA = "relevant"
MAX_ATTEMPTS = 3                # hint-writing attempts

WRITER_FORMAT = """\
A teacher has already diagnosed the mistake (below). Turn it into ONE hint. You do not know the
solution, so do not invent one, and do not add other problems.
Answer in exactly this format:
<quote>the shortest part of the STUDENT'S query that contains the mistake, copied exactly</quote>
<hint>1-2 sentences: what this part does wrong, then one guiding question. No corrected code.</hint>"""


def build_messages(ctx: HintContext) -> list[dict]:
    """The first call (diagnosis), shared with two_step."""
    return two_step.build_messages(ctx)


def writer_messages(ctx: HintContext, diagnosis: str) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES + "\n\n" + WRITER_FORMAT},
        {"role": "user", "content": case_without_solution(ctx, SCHEMA)
                                    + f"\n\n## Teacher's diagnosis (the student never sees it)\n{diagnosis}"
                                    + "\n\nAnswer now in the <quote>/<hint> format."},
    ]


def generate(ctx: HintContext, llm) -> tuple[str, str]:
    diagnosis = two_step.sanitize_diagnosis(llm.complete(build_messages(ctx)))
    transcript = [f"[diagnosis]\n{diagnosis}"]
    hint = complete_checked(llm, writer_messages(ctx, diagnosis), grounded_hint, ctx, MAX_ATTEMPTS, transcript)
    return hint, "\n\n".join(transcript)
