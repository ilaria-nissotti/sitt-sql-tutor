"""Free questions in the student app: the Theory chat and "Ask about this task".

Hints for a wrong query are made by sitt.hints with a prompting strategy.
This module covers the two places where students type their own question.
Both prompts ask for JSON so the app can render the answer in its fixed
design (explanation, query-order chips, a quiz question). The theory chat does
not read the student's slides: they are confidential and must not reach an online model.
"""

from __future__ import annotations

import json
import re

from sitt.checker import CheckResult
from sitt.database import compact_schema
from sitt.hints import detect_leak
from sitt.llm import LLMClient, LLMError
from sitt.tasks import Task

THEORY_SYSTEM = """You are the theory tutor of a university SQL course. Explain concepts briefly and
clearly, in plain language, with small examples. You do not solve practice tasks: if the
student asks you to write a query for a task or exercise, set "redirect" to true and tell
them to open the task in Practice, where they get hints step by step.

Course units (use the id number in "unit"): {units}

Answer only with JSON in this shape (leave out fields you don't need):
{{
  "text": "the explanation",
  "redirect": false,
  "unit": 4,
  "steps": [{{"label": "1 from", "highlight": false}}],
  "quiz": {{"question": "...", "options": ["...", "..."], "answer": "one of the options",
           "explain": "why", "wrong": "nudge after a wrong answer"}}
}}
Use "unit" for the id of the unit the question is about (or null). Use "steps" only when
the order in which a query runs matters. Never mention slide numbers. Add a "quiz" when a short check
question helps the student test their understanding."""

TASK_SYSTEM = """You are an SQL tutor. The student is working on a practice task and asks a question
about it. Answer in at most three sentences and help them think for themselves. Never
write the corrected query or any SQL that solves the task. If they ask for the solution,
say you can't give it and suggest the next hint.

Answer only with JSON: {"text": "your reply"}"""

NO_SOLUTION = "I can't give you the solution, but the next hint will bring you one step closer."


class ChatError(Exception):
    """The answer could not be produced. The message is safe to show to students."""


def _parse(reply: str) -> dict:
    """The JSON object in a reply; a reply without JSON becomes plain text."""
    match = re.search(r"\{.*\}", reply, re.S)
    if match:
        try:
            data = json.loads(match.group())
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"text": reply.strip()}


def _ask(client: LLMClient, system: str, user: str) -> dict:
    try:
        reply = client.complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
    except LLMError as error:
        raise ChatError(str(error)) from error
    if not reply:
        raise ChatError("The tutor gave an empty answer. Please try again.")
    return _parse(reply)


def _clean_theory(data: dict, unit_ids: set[int]) -> dict:
    """Keep only well-formed parts, so a sloppy reply still renders."""
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ChatError("The tutor's answer could not be read. Please try again.")
    try:
        unit = int(data.get("unit"))
    except (TypeError, ValueError):
        unit = None
    answer = {"text": text.strip(), "redirect": data.get("redirect") is True,
              "unit": unit if unit in unit_ids else None, "steps": [], "quiz": None}
    for step in data.get("steps") or []:
        if isinstance(step, dict) and isinstance(step.get("label"), str):
            answer["steps"].append({"label": step["label"], "highlight": step.get("highlight") is True})
    quiz = data.get("quiz")
    if (isinstance(quiz, dict) and isinstance(quiz.get("question"), str)
            and isinstance(quiz.get("options"), list) and len(quiz["options"]) >= 2
            and all(isinstance(o, str) for o in quiz["options"]) and quiz.get("answer") in quiz["options"]):
        answer["quiz"] = {"question": quiz["question"], "options": quiz["options"], "answer": quiz["answer"],
                          "explain": str(quiz.get("explain") or ""), "wrong": str(quiz.get("wrong") or "")}
    return answer


def answer_theory(question: str, units, client: LLMClient) -> dict:
    """Answer a theory question. units: the course units (sitt.units.load_units()).
    Returns text, redirect, unit (an id or None), steps, quiz."""
    listing = json.dumps([{"id": u.id, "name": u.name} for u in units], ensure_ascii=False)
    system = THEORY_SYSTEM.format(units=listing)
    return _clean_theory(_ask(client, system, question), {u.id for u in units})


def answer_task_question(question: str, task: Task, student_sql: str, check: CheckResult | None,
                         client: LLMClient) -> str:
    """Answer a question about the current task, without giving the solution away."""
    user = (f"Task: {task.text}\n\nDatabase schema:\n{compact_schema(task.db_id)}\n\n"
            f"Student query:\n{student_sql or '(empty)'}\n\n"
            f"Check result: {check.message if check else 'not checked yet'}\n\n"
            f"Student question: {question}")
    reply = str(_ask(client, TASK_SYSTEM, user).get("text") or "").strip()
    if not reply:
        raise ChatError("The tutor's answer could not be read. Please try again.")
    leak, _ = detect_leak(task, reply)
    return NO_SOLUTION if leak else reply
