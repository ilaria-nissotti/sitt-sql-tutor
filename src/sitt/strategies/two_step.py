"""Two step: one LLM call diagnoses, a second call writes the hint WITHOUT the solution.

Call 1 (diagnosis) sees the reference solution and the code-based analysis and
writes a short, structured diagnosis in words.
Call 2 (hint) sees the exercise, the student's query and that diagnosis, but
never the reference solution, so it cannot copy it.

Uses 2 LLM calls per hint (about twice the tokens of zero_shot).
"""

import re

from sitt.strategies._improved import STRICT_RULES, analysis_block, case_without_solution, clean_plain
from sitt.strategies.common import HintContext, describe_case

NAME = "two_step"
DESCRIPTION = "Call 1 diagnoses (sees solution + code analysis); call 2 writes the hint without the solution."
GROUP = "improved"

INCLUDE_SOLUTION = True         # call 1 only
SCHEMA = "relevant"

DIAGNOSIS_PROMPT = """\
You are an SQL teacher analysing a student's wrong query. Do NOT write a hint yet.
Use the automatic analysis (computed by code, reliable) and the reference solution to name
the real mistake. Answer in exactly this format, in plain words, with NO SQL code:
PART: <the part of the student's query that is wrong, copied exactly from the student's query>
CONCEPT: <the SQL concept behind the mistake, 2-6 words>
MISTAKE: <one sentence: what that part does wrong and what effect it has on the result>"""

WRITER_INSTRUCTIONS = """\
A teacher has already diagnosed the mistake (below). Turn that diagnosis into ONE hint for the
student: name the part of their query, say what it does wrong, and end with a guiding question.
Do not add other problems. You do not know the solution, so do not invent one."""


def build_messages(ctx: HintContext) -> list[dict]:
    """The first call (diagnosis). The second call is built in generate()."""
    return [
        {"role": "system", "content": DIAGNOSIS_PROMPT},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\n" + analysis_block(ctx, show_reference=True)},
    ]


def sanitize_diagnosis(text: str) -> str:
    """Keep only the PART/CONCEPT/MISTAKE lines and drop code blocks, so no solution reaches call 2."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    lines = [ln.strip() for ln in text.splitlines() if re.match(r"\s*(PART|CONCEPT|MISTAKE)\s*:", ln, re.I)]
    return "\n".join(lines) or text.strip()


def writer_messages(ctx: HintContext, diagnosis: str) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES + "\n\n" + WRITER_INSTRUCTIONS},
        {"role": "user", "content": case_without_solution(ctx, SCHEMA)
                                    + f"\n\n## Teacher's diagnosis (the student never sees it)\n{diagnosis}"
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def generate(ctx: HintContext, llm) -> tuple[str, str]:
    diagnosis = sanitize_diagnosis(llm.complete(build_messages(ctx)))
    reply = llm.complete(writer_messages(ctx, diagnosis))
    return clean_plain(reply), f"[diagnosis]\n{diagnosis}\n\n[hint]\n{reply}"

