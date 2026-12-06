"""A/B test of two hint prompts in the student app: every hint is written by both, the student picks one.

When a student asks for a hint, both strategies write one (at the same time). The two hints are shown
as "Option A" and "Option B" in random order, so the side doesn't decide. The student clicks the one
that helps more and may say why. Each vote is one row in the table hint_votes of the shared database
(sitt.shared_store.save_vote); the view hint_vote_counts counts the votes per prompt (SQL in the README).
Without the shared database, or when saving fails, the vote is added to output/hint_votes.jsonl.

Each strategy continues its own hints: the 2nd hint of a strategy sees that strategy's 1st hint, as
in the prompt testing, so both ladders work as designed.

    SITT_AB_TEST=off      turns it off: one hint from SITT_STRATEGY, as before (default: on)

Only in the student app, never in testing mode.
"""

from __future__ import annotations

import json
import logging
import os
import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sitt import shared_store
from sitt.hints import HintResult, generate_hint
from sitt.paths import OUTPUT_DIR

log = logging.getLogger(__name__)

# The two prompts compared: the app's own strategy and the best prompt of the prompt testing.
STRATEGIES = ("self_check_ladder", "s5_few_shot")
LOCAL_FILE = OUTPUT_DIR / "hint_votes.jsonl"


def enabled() -> bool:
    return os.environ.get("SITT_AB_TEST", "on").strip().lower() not in ("off", "0", "false", "no")


def own_history(hints: list[dict], strategy: str) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """(earlier hint texts, the concept ids each was about) as this strategy wrote them.

    hints: the task's hints in the app; an A/B round keeps both hints in hint["ab"]["hints"]."""
    from sitt.ui.practice import covered_by    # here: sitt.ui.practice imports streamlit
    texts, problems = [], []
    for h in hints:
        own = h.get("ab", {}).get("hints", {}).get(strategy)
        texts.append(own["text"] if own else h["text"])
        problems.append(covered_by({**h, "text": texts[-1]}))
    return tuple(texts), tuple(problems)


def generate_pair(task, sql, check, strategies: dict, clients: dict, hints: list[dict],
                  cache=None) -> dict[str, HintResult]:
    """{strategy name: HintResult} for both strategies, asked at the same time.

    strategies: {name: Strategy}; clients: {name: a client of its own} (clients aren't shared between
    threads)."""
    def ask(name):
        texts, problems = own_history(hints, name)
        return name, generate_hint(task, sql, check, strategies[name], clients[name], texts, problems, cache=cache)

    with ThreadPoolExecutor(max_workers=len(strategies)) as pool:
        return dict(pool.map(ask, list(strategies)))


def usable(result: HintResult) -> bool:
    """A hint that can be shown: no error, not empty, no suspected leak."""
    return not result.error and bool(result.hint) and not result.leak_suspected


def shuffled(names) -> list[str]:
    """The order shown: [Option A's strategy, Option B's strategy], random."""
    order = list(names)
    random.shuffle(order)
    return order


def vote_row(*, profile_id: str, nickname: str, task_id: str, hint_number: int, student_sql: str,
             ab: dict, chosen: str, reason: str) -> dict:
    """One row of hint_votes. ab: the round's hint["ab"] ({"order": [...], "hints": {name: {...}}});
    chosen: "A" or "B"."""
    a, b = ab["order"]
    hints = ab["hints"]
    return {
        "profile_id": profile_id,
        "nickname": nickname or "",
        "task_id": task_id,
        "hint_number": hint_number,
        "student_sql": student_sql,
        "chosen_option": chosen,
        "chosen_strategy": a if chosen == "A" else b,
        "reason": reason.strip(),
        "option_a_strategy": a,
        "option_a_hint": hints[a]["text"],
        "option_a_model": hints[a].get("model", ""),
        "option_b_strategy": b,
        "option_b_hint": hints[b]["text"],
        "option_b_model": hints[b].get("model", ""),
    }


def save_vote(row: dict) -> str:
    """Store a vote: in the shared database, else in output/hint_votes.jsonl. Returns where it went."""
    if shared_store.save_vote(row):
        return "database"
    try:
        LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOCAL_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps({**row, "created_at": datetime.now(timezone.utc).isoformat()},
                               ensure_ascii=False) + "\n")
        return "file"
    except OSError as error:            # e.g. a read-only disk: the vote is lost, the app goes on
        log.warning("A/B vote could not be saved: %s", error)
        return ""


__all__ = ["STRATEGIES", "enabled", "generate_pair", "own_history", "save_vote", "shuffled", "usable",
           "vote_row"]
