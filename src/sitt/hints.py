"""Generating a hint: strategy + LLM + leak check.

    from sitt.hints import generate_hint
    from sitt.llm import LLMClient
    from sitt.strategies import get_strategy

    result = generate_hint(task, student_sql, check_result,
                           strategy=get_strategy("few_shot"),
                           client=LLMClient.from_name("gemini-flash"))
    print(result.hint)

Every hint is checked automatically for leaks: does it contain the reference
solution, or any SQL that would solve the task? The result is reported in
`HintResult.leak_suspected` (it is not hidden from the evaluation, so the team
can measure how often each strategy leaks).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, replace

from sitt.checker import CheckResult, check_query
from sitt.llm import LLMClient, LLMError
from sitt.strategies import Strategy
from sitt.strategies.common import HintContext
from sitt.tasks import Task


@dataclass
class HintResult:
    """A generated hint plus everything needed to evaluate it."""

    hint: str                       # what the student sees
    raw_reply: str                  # full LLM reply (e.g. incl. chain-of-thought analysis)
    messages: list[dict]            # the exact prompt that was sent
    strategy: str
    model: str
    seconds: float                  # time the LLM call took
    prompt_tokens: int = 0          # tokens sent (as reported by the provider)
    reply_tokens: int = 0           # tokens received, incl. hidden reasoning
    leak_suspected: bool = False
    leak_reason: str = ""
    error: str = ""                 # set if the LLM call failed
    calls: int = 1                  # number of LLM calls (multi-step strategies make several)
    cached: bool = False            # reused from the hint cache (no model call)


class _CountingLLM:
    """Wraps an LLMClient for multi-call strategies: adds up tokens and keeps every prompt sent."""

    def __init__(self, client: LLMClient):
        self._client = client
        self.name = client.name
        self.config = client.config
        self.messages: list[dict] = []
        self.prompt_tokens = self.reply_tokens = self.calls = 0

    def complete(self, messages: list[dict]) -> str:
        self.calls += 1
        if self.messages:
            self.messages.append({"role": "system", "content": f"----- LLM call {self.calls} -----"})
        self.messages += messages
        reply = self._client.complete(messages)
        self.prompt_tokens += self._client.last_usage.prompt
        self.reply_tokens += self._client.last_usage.reply
        return reply


def generate_hint(task: Task, student_sql: str, check: CheckResult, strategy: Strategy,
                  client: LLMClient, previous_hints: tuple[str, ...] = (),
                  previous_problems: tuple[tuple[str, ...], ...] = (), cache=None) -> HintResult:
    """Ask the LLM for one hint using the given strategy. Never raises for API errors.

    previous_problems: per earlier hint, the concept ids of the mistakes it was about.
    cache: a sitt.hint_cache.HintCache. The same prompt then gets the same hint without a model
           call (result.cached = True). Only hints without errors and without a suspected leak are stored.
    """
    ctx = HintContext(task=task, student_sql=student_sql, check=check, previous_hints=previous_hints,
                      previous_problems=previous_problems)
    if cache is None:
        return _generate_uncached(ctx, strategy, client)
    from sitt.hint_cache import prompt_key   # here, to keep this module importable on its own

    key = prompt_key(client.name, strategy.name, strategy.build_messages(ctx))
    stored = cache.get(key)
    if stored is not None:
        return replace(HintResult(**stored), seconds=0.0, prompt_tokens=0, reply_tokens=0, calls=0, cached=True)
    result = _generate_uncached(ctx, strategy, client)
    if result.hint and not result.error and not result.leak_suspected:
        cache.put(key, asdict(result))
    return result


def _generate_uncached(ctx: HintContext, strategy: Strategy, client: LLMClient) -> HintResult:
    if strategy.generate is not None:
        return _generate_multi_call(ctx, strategy, client)
    task = ctx.task
    messages = strategy.build_messages(ctx)

    start = time.perf_counter()
    try:
        reply = client.complete(messages)
        error = ""
    except LLMError as exc:
        reply, error = "", str(exc)
    seconds = time.perf_counter() - start

    hint = strategy.extract_hint(reply) if reply else ""
    leak, reason = detect_leak(task, hint) if hint else (False, "")
    return HintResult(hint=hint, raw_reply=reply, messages=messages, strategy=strategy.name,
                      model=client.name, seconds=round(seconds, 2),
                      prompt_tokens=client.last_usage.prompt, reply_tokens=client.last_usage.reply,
                      leak_suspected=leak, leak_reason=reason, error=error)


def _generate_multi_call(ctx: HintContext, strategy: Strategy, client: LLMClient) -> HintResult:
    """For strategies with their own generate(ctx, llm): several LLM calls, tokens added up."""
    llm = _CountingLLM(client)
    start = time.perf_counter()
    try:
        hint, transcript = strategy.generate(ctx, llm)
        error = ""
    except LLMError as exc:
        hint, transcript, error = "", "", str(exc)
    seconds = time.perf_counter() - start
    leak, reason = detect_leak(ctx.task, hint) if hint else (False, "")
    return HintResult(hint=hint, raw_reply=transcript, messages=llm.messages, strategy=strategy.name,
                      model=client.name, seconds=round(seconds, 2), prompt_tokens=llm.prompt_tokens,
                      reply_tokens=llm.reply_tokens, leak_suspected=leak, leak_reason=reason, error=error,
                      calls=llm.calls)


# --------------------------------------------------------------------------- #
# Leak detection
# --------------------------------------------------------------------------- #

def _squash(sql: str) -> str:
    """Lowercase, single spaces, no trailing semicolon: for comparing SQL text."""
    return re.sub(r"\s+", " ", sql).strip().rstrip(";").strip().lower()


_CODE_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)
_SQL_START = re.compile(r"^\s*(SELECT|WITH|UPDATE|INSERT|DELETE)\b", re.I)


def extract_sql_fragments(text: str) -> list[str]:
    """SQL found in a hint: fenced code blocks, plus lines that start with SELECT/WITH/...

    A plain-text fragment continues until an empty line.
    """
    fragments = [m.group(1).strip() for m in _CODE_BLOCK.finditer(text)]
    rest = _CODE_BLOCK.sub("\n\n", text)

    current: list[str] = []
    for line in rest.splitlines() + [""]:
        if current:
            if line.strip():
                current.append(line)
                continue
            fragments.append("\n".join(current).strip())
            current = []
        elif _SQL_START.match(line):
            current = [line]
    # Inline SQL in a sentence, e.g. `SELECT ... FROM ...`
    fragments += [m.group(1) for m in re.finditer(r"`([^`]*\b(?:SELECT|UPDATE|INSERT)\b[^`]*)`", rest, re.I)]
    return [f for f in fragments if f]


def detect_leak(task: Task, hint: str) -> tuple[bool, str]:
    """Return (leak suspected?, reason).

    A hint leaks if it contains the reference solution's text, or if any SQL in
    it passes the checker (i.e. would solve the task when copied).
    """
    gold = _squash(task.gold_sql)
    if gold and gold in _squash(hint):
        return True, "hint contains the reference solution"

    for fragment in extract_sql_fragments(hint):
        try:
            if check_query(task, fragment).correct:
                return True, "hint contains SQL that solves the task"
        except Exception:   # a broken fragment is not a leak
            continue
    return False, ""
