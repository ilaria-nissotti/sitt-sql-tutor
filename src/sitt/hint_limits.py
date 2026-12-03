"""At most N hints per student and day, so one student can't use up everyone's model quota.

    limit = DailyHintLimit(30)
    if limit.allowed(student_id, today):
        ...ask for the hint...
        limit.record(student_id, today)

Counted on the server, per random student id (from the browser profile, sitt.profile_store), so
editing the browser data doesn't get around it. Every hint counts, also one from the hint cache:
that keeps the rule simple for students ("30 hints a day"). The counts are in memory and start
from zero after a server restart. Set the number with the environment variable SITT_HINTS_PER_DAY.
"""

from __future__ import annotations

import os
import threading
from datetime import date

DEFAULT_HINTS_PER_DAY = 30


def hints_per_day() -> int:
    try:
        return max(0, int(os.environ.get("SITT_HINTS_PER_DAY", DEFAULT_HINTS_PER_DAY)))
    except ValueError:
        return DEFAULT_HINTS_PER_DAY


class DailyHintLimit:
    def __init__(self, per_day: int):
        self.per_day = per_day
        self._counts: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def used(self, student_id: str, day: date) -> int:
        with self._lock:
            return self._counts.get((student_id, day.isoformat()), 0)

    def left(self, student_id: str, day: date) -> int:
        return max(0, self.per_day - self.used(student_id, day))

    def allowed(self, student_id: str, day: date) -> bool:
        return self.left(student_id, day) > 0

    def record(self, student_id: str, day: date) -> None:
        with self._lock:
            key = (student_id, day.isoformat())
            self._counts[key] = self._counts.get(key, 0) + 1
            # forget earlier days, so the dict doesn't grow forever
            today = day.isoformat()
            for old in [k for k in self._counts if k[1] < today]:
                del self._counts[old]
