"""Shared pieces for the "improved" strategy group (files starting with "_" are not strategies).

They target the two problems seen with small models (e.g. llama3.1:8b):

* wrong diagnosis: the hint blames something that is not the mistake, or
  mentions aliases/columns that don't exist  ->  code-based diagnosis
  (`sitt.diagnosis`), grounding the hint in a quote of the student's query,
  and checking hints before showing them;
* giving the fix away  ->  keep the reference solution away from the model that
  writes the hint, and reject hints that contain the corrected code.
"""

from __future__ import annotations

import re

from sitt.diagnosis import Finding, describe_findings, diagnose, norm, reference_fragments
from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_check, schema_for_prompt

STRICT_RULES = SYSTEM_RULES + """
- Do not write the corrected code, operator, keyword or value: describe what goes wrong and let
  the student work out the fix.
- Only mention tables, aliases and columns that appear in the student's query or the schema.
- Do not start with "You're close" or similar; start with the part of the query that is wrong."""

MAX_SENTENCES = 4


def findings_for(ctx: HintContext) -> list[Finding]:
    return diagnose(ctx.task.gold_sql, ctx.student_sql, ctx.task.text)


def case_without_solution(ctx: HintContext, schema: str = "relevant") -> str:
    """Exercise, schema, student's query and checker result. No reference solution."""
    parts = []
    schema_text = schema_for_prompt(ctx, schema)
    if schema_text:
        parts.append(f"## Database schema\n{schema_text}")
    parts.append(f"## Exercise\n{ctx.task.text}")
    parts.append(f"## Student's query\n```sql\n{ctx.student_sql.strip()}\n```")
    parts.append(f"## Automatic check\n{describe_check(ctx.check)}")
    if ctx.previous_hints:
        given = "\n".join(f"{i}. {h}" for i, h in enumerate(ctx.previous_hints, 1))
        parts.append(f"## Hints already given\n{given}")
    return "\n\n".join(parts)


def analysis_block(ctx: HintContext, show_reference: bool) -> str:
    return ("## Automatic analysis (computed by code, reliable; the student never sees it)\n"
            + describe_findings(findings_for(ctx), show_reference=show_reference))


# --------------------------------------------------------------------------- #
# Parsing replies
# --------------------------------------------------------------------------- #

def tag(reply: str, name: str) -> str:
    """Text inside <name>...</name> (the closing tag may be missing)."""
    match = re.search(rf"<{name}>(.*?)(?:</{name}>|$)", reply, re.S | re.I)
    return match.group(1).strip() if match else ""


def grounded_hint(reply: str) -> str:
    """'<quote>part</quote><hint>text</hint>' -> 'Look at `part`: text'. Falls back to the plain reply."""
    quote, hint = tag(reply, "quote"), tag(reply, "hint")
    if not hint:
        hint = re.sub(r"<quote>.*?</quote>", "", reply, flags=re.S | re.I).strip()
    quote = quote.strip("`").strip()
    return f"Look at `{quote}`: {hint}" if quote and hint else hint


def clean_plain(reply: str) -> str:
    """Remove a leading 'Hint:' label and surrounding quotes."""
    reply = re.sub(r"^\s*(hint|answer)\s*:\s*", "", reply.strip(), flags=re.I)
    return reply.strip().strip('"').strip()


# --------------------------------------------------------------------------- #
# Checking a hint before it is shown
# --------------------------------------------------------------------------- #

def problems_with_hint(ctx: HintContext, hint: str) -> str:
    """Why a hint should not be shown ('' = fine). Deterministic checks only."""
    from sitt.hints import detect_leak   # imported here: sitt.hints imports the strategies package

    if not hint.strip():
        return "the hint is empty"
    leak, reason = detect_leak(ctx.task, hint)
    if leak:
        return reason

    student = norm(ctx.student_sql)
    hint_norm = norm(hint)
    for fragment in reference_fragments(findings_for(ctx)):
        if fragment in hint_norm and fragment not in student:
            return "the hint contains the corrected part of the query, which gives the fix away"

    # alias.column references must use aliases that exist in the student's query
    known = {w.lower() for w in re.findall(r"[A-Za-z_]\w*", ctx.student_sql + " " + schema_for_prompt(ctx, "compact"))}
    for alias, column in re.findall(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b", hint):
        if alias.lower() in {"e", "i"}:          # "e.g", "i.e"
            continue
        if alias.lower() not in known:
            return f"the hint mentions '{alias}.{column}', but the student's query has no alias '{alias}'"

    # quoted code must come from the student's query (otherwise it is invented or gives the fix away)
    for code in re.findall(r"`([^`]+)`", hint):
        if len(code.split()) >= 2 and norm(code) not in student:
            return f"the hint quotes `{code}`, which is not part of the student's query"

    sentences = [s for s in re.split(r"(?<=[.!?])\s+", hint.strip()) if s]
    if len(sentences) > MAX_SENTENCES:
        return f"the hint is too long ({len(sentences)} sentences, at most {MAX_SENTENCES})"
    return ""


def complete_checked(llm, messages: list[dict], parse, ctx: HintContext, attempts: int = 3,
                     transcript: list[str] | None = None, extra_check=None) -> str:
    """Ask for a hint, check it, and ask again with the reason if it fails (at most `attempts` calls).

    Returns the first hint that passes; if none passes, the last one (the leak check
    in the evaluation will still flag it).
    """
    transcript = transcript if transcript is not None else []
    messages = list(messages)
    hint = ""
    for attempt in range(1, attempts + 1):
        reply = llm.complete(messages)
        hint = parse(reply)
        problem = problems_with_hint(ctx, hint) or (extra_check(hint) if extra_check else "")
        transcript.append(f"[attempt {attempt}]\n{reply}\n[check] {problem or 'passed'}")
        if not problem:
            return hint
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": f"That hint cannot be shown: {problem}. Write a new hint "
                                                 f"that fixes this and follows all the rules, in the same format."}]
    return hint
