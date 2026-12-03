"""Self check with a hint ladder per mistake: each mistake gets its own next step.

Same as self_check (code diagnosis + automatic checks, rejected hints are regenerated), but the
code decides, for every mistake still in the query, how far the hint may go:

    level 1  the mistake is new: say what is wrong and what that part of the query does now
    level 2  pointed out once, still there: name the idea the fix needs (its "Concept")
    level 3  pointed out twice, still there: the shape of the fix in words, still without code

Every hint covers all mistakes still in the query (at most 3), each at its own level, so a
student who ignores ① does not lose it, and a mistake that changes form ('null' -> = NULL) keeps
its level (mistakes are identified by their concept id). Mistakes fixed since the last hint are
named, so the hint can say so. The student sees the wrong parts marked ①, ②, ... in the editor;
the prompt uses the same symbols, and a hint that leaves out a marked mistake is rejected.

Kept as a separate strategy, so results of self_check stay comparable.
"""

from dataclasses import dataclass

from sitt.concepts import get_concept, mentioned_in
from sitt.diagnosis import Finding, numbered_problems
from sitt.strategies._improved import STRICT_RULES, case_without_solution, clean_plain, complete_checked, findings_for
from sitt.strategies.common import HintContext

NAME = "self_check_ladder"
DESCRIPTION = "self_check + a hint ladder per mistake: 1 what is wrong, 2 the idea of the fix, 3 its shape."
GROUP = "improved"

INCLUDE_SOLUTION = False
SCHEMA = "relevant"
MAX_ATTEMPTS = 3
MAX_PROBLEMS = 3     # mistakes covered by one hint

INSTRUCTIONS = """\
An automatic analysis below already found what is wrong. Trust it, and do not mention problems
that are not in it. Never copy a "reference part" into the hint: it is the fix.
Never suggest using another table or column unless the analysis names it.
The student sees the wrong parts of their query marked with ①, ②, ... Refer to them with these
symbols ("In ①, ..."). Problems without a symbol are about something missing.
Cover EVERY problem listed, in the order given, one short sentence each, and go exactly
as far as its level says. Say each thing once: don't repeat or rephrase what you already said, and
use each symbol only once. If problems were fixed since the last hint, start by saying so in a few
words."""

LEVELS = {
    1: "level 1 (new): say what is wrong and what this part does now (its effect). Do not say how to fix it.",
    2: ("level 2 (already pointed out once, still not fixed): do not repeat the earlier hint. Name the "
        "idea the fix needs, using its Concept. Here you MAY name the SQL keyword that the idea is about "
        "(e.g. \"LIKE compares with a pattern\", \"IS NULL tests for a missing value\", \"GROUP BY\"), "
        "but do not write the corrected condition or any code. If the student already did part of it "
        "(e.g. already uses a wildcard), say what is still missing."),
    3: ("level 3 (pointed out twice, still not fixed): describe the shape of the fix in words, step "
        "by step, so the student only has to write it. Do not write SQL code, values or operators."),
}

DML_NOTE = """\
This task changes data (INSERT/UPDATE/DELETE): talk about which rows get changed, not about
"results" or "output"."""


@dataclass(frozen=True)
class Item:
    symbol: str          # "①" if marked in the student's query, else ""
    finding: Finding
    level: int           # 1..3


def _history(ctx: HintContext) -> list[tuple[str, ...]]:
    """Concept ids each earlier hint was about. Known from the app; otherwise guessed from the hint texts."""
    if len(ctx.previous_problems) == len(ctx.previous_hints):
        return [tuple(p) for p in ctx.previous_problems]
    current = [f.concept_id for f in findings_for(ctx) if f.concept_id]
    return [tuple(c for c in current if mentioned_in(text, c)) for text in ctx.previous_hints]


def plan(ctx: HintContext) -> tuple[list[Item], list[str]]:
    """(the mistakes this hint covers with their level, concept ids fixed since the last hint)."""
    history = _history(ctx)
    problems = numbered_problems(ctx.student_sql, findings_for(ctx))
    problems = sorted(problems, key=lambda p: (p[0] == "", p[0]))   # ①, ②, ... first, then missing parts
    items = []
    for symbol, f in problems[:MAX_PROBLEMS]:
        times = sum(1 for covered in history if f.concept_id and f.concept_id in covered)
        items.append(Item(symbol, f, min(times + 1, max(LEVELS))))
    now = {f.concept_id for _, f in problems}
    fixed = [c for c in (history[-1] if history else ()) if c not in now]
    return items, fixed


def problems_block(ctx: HintContext) -> str:
    """The plan as text for the prompt: each problem with its symbol, level and the analysis."""
    items, fixed = plan(ctx)
    lines = []
    if fixed:
        names = ", ".join(get_concept(c).name for c in fixed)
        lines.append(f"## Fixed since the last hint\n- {names} (the student fixed this; say so briefly)")
    if not items:
        lines.append("## Problems found by code\n- No difference found automatically; "
                     "look at the checker's row comparison.")
        return "\n\n".join(lines)
    out = [f"## Problems to cover in this hint ({len(items)}; reliable, found by code)"]
    for n, it in enumerate(items, 1):
        f = it.finding
        label = f"Problem {it.symbol}" if it.symbol else f"Problem {n} (no symbol: something is missing)"
        line = f"- {label} [{f.clause}] {f.message}"
        if f.concept:
            line += f" Concept: {f.concept}."
        line += f"\n    Go to {LEVELS[it.level]}"
        if f.student:
            line += "\n    student's part: " + " ".join(f.student.split())
        if f.reference:
            line += "\n    reference part (the fix, never copy it): " + " ".join(f.reference.split())
        out.append(line)
    lines.append("\n".join(out))
    return "\n\n".join(lines)


def missing_symbols(ctx: HintContext, hint: str) -> str:
    """'' if the hint mentions every marked problem of the plan, else why it must be rewritten."""
    items, _ = plan(ctx)
    left_out = [it.symbol for it in items if it.symbol and it.symbol not in hint]
    if left_out:
        return (f"the hint does not talk about {' and '.join(left_out)}; every marked problem must be "
                f"covered, each referred to by its symbol")
    return ""


def build_messages(ctx: HintContext) -> list[dict]:
    system = STRICT_RULES + "\n\n" + INSTRUCTIONS
    if ctx.task.kind == "dml":
        system += "\n\n" + DML_NOTE
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": case_without_solution(ctx, SCHEMA) + "\n\n" + problems_block(ctx)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def extract_hint(reply: str) -> str:
    return clean_plain(reply)


def generate(ctx: HintContext, llm) -> tuple[str, str]:
    transcript: list[str] = []
    hint = complete_checked(llm, build_messages(ctx), clean_plain, ctx, MAX_ATTEMPTS, transcript,
                            extra_check=lambda h: missing_symbols(ctx, h))
    return hint, "\n\n".join(transcript)
