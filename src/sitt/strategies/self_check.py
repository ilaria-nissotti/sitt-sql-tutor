"""Self check: generate a hint, check it with code, and ask again if it fails.

Uses the diff_guided prompt. Every hint is checked before it is shown:
  * leak check (contains the solution or SQL that solves the task)
  * contains the corrected fragment of the query (gives the fix away)
  * mentions aliases that are not in the student's query (made up)
  * quotes code that is not in the student's query (made up, or the fix)
  * longer than 4 sentences
If a check fails, the model is told why and asked for a new hint (at most 3 calls).
"""

from sitt.strategies import diff_guided
from sitt.strategies._improved import clean_plain, complete_checked
from sitt.strategies.common import HintContext

NAME = "self_check"
DESCRIPTION = "diff_guided + automatic checks on each hint; rejected hints are regenerated (max 3 calls)."
GROUP = "improved"

INCLUDE_SOLUTION = False
SCHEMA = "relevant"
MAX_ATTEMPTS = 3


def build_messages(ctx: HintContext) -> list[dict]:
    return diff_guided.build_messages(ctx)


def generate(ctx: HintContext, llm) -> tuple[str, str]:
    transcript: list[str] = []
    hint = complete_checked(llm, build_messages(ctx), clean_plain, ctx, MAX_ATTEMPTS, transcript)
    return hint, "\n\n".join(transcript)
