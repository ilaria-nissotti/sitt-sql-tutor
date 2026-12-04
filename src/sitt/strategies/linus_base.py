"""Linus: base prompt. Short and simple, no SYSTEM_RULES.

The starting point for one-change-at-a-time experiments: copy this file,
change ONE thing (e.g. add examples), give it a new NAME, and compare.
"""

from sitt.strategies.common import HintContext

NAME = "linus_base"
DESCRIPTION = "Linus: short base prompt, no system rules (starting point)."
GROUP = "linus"

# ---- The instructions (system prompt): who the tutor is and what to do ----
SYSTEM_PROMPT = """\
You are a friendly SQL tutor for university students.
The student's query is wrong. Write ONE short hint that helps them find the mistake themselves.
Do not give the corrected query."""


# ---- The case data (user prompt): filled in automatically for each test case ----
def build_messages(ctx: HintContext) -> list[dict]:
    user_prompt = f"""\
Exercise:
{ctx.task.text}

Student's query:
{ctx.student_sql}

Checker result: {ctx.check.message}

Write the hint now."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
