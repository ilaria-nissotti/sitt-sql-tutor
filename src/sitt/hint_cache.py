"""Hint cache: the same prompt gets the same hint, without asking the model again.

Students often make the same mistake on the same task. When the prompt is exactly the same
(same task, same query, same diagnosis, same earlier hints, same strategy and model), the hint
from before is reused. That saves model calls (free daily limits) and time.

    cache = HintCache(max_entries=2000)
    result = generate_hint(..., cache=cache)      # result.cached tells whether it was reused

The cache lives in the server's memory and is shared by everyone using that server; it is empty
again after a restart. Only good hints are stored: no errors, no suspected leaks. The evaluation
(run_eval.py) does not use it, so every case there is a fresh model call.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict


def prompt_key(model: str, strategy: str, messages: list[dict]) -> str:
    """A short, stable key for one prompt."""
    raw = json.dumps({"model": model, "strategy": strategy, "messages": messages}, sort_keys=True,
                     ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class HintCache:
    """A thread-safe, size-limited store {prompt key: stored result}. Oldest entries go first."""

    def __init__(self, max_entries: int = 2000):
        self.max_entries = max_entries
        self._data: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> dict | None:
        with self._lock:
            value = self._data.get(key)
            if value is None:
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return dict(value)

    def put(self, key: str, value: dict) -> None:
        with self._lock:
            self._data[key] = dict(value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)
