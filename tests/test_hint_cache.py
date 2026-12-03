"""Hint cache (same prompt, same hint, no model call) and the daily hint limit per student."""

from datetime import date, timedelta

from sitt.checker import check_query
from sitt.hint_cache import HintCache
from sitt.hint_limits import DailyHintLimit, hints_per_day
from sitt.hints import generate_hint
from sitt.llm import TokenUsage
from sitt.strategies import available_strategies
from sitt.tasks import get_task


class CountingClient:
    """Fake model: counts calls and returns a fixed reply."""

    name = "fake"
    config: dict = {}

    def __init__(self, reply="Look at how the WHERE clause compares department."):
        self.reply = reply
        self.calls = 0
        self.last_usage = TokenUsage()

    def complete(self, messages):
        self.calls += 1
        return self.reply


TASK = get_task("B4")
WRONG = "SELECT first_name, last_name FROM employees WHERE department = Sales"
CHECK = check_query(TASK, WRONG)


def hint(client, cache, sql=WRONG, previous=(), strategy="zero_shot"):
    check = CHECK if sql == WRONG else check_query(TASK, sql)
    return generate_hint(TASK, sql, check, available_strategies()[strategy], client, previous, cache=cache)


def test_same_prompt_is_answered_from_the_cache():
    cache, client = HintCache(), CountingClient()
    first = hint(client, cache)
    second = hint(client, cache)
    assert client.calls == 1
    assert not first.cached and second.cached and second.hint == first.hint and second.calls == 0


def test_different_query_or_earlier_hints_ask_the_model_again():
    cache, client = HintCache(), CountingClient()
    hint(client, cache)
    hint(client, cache, sql="SELECT first_name FROM employees WHERE department = Sales")
    hint(client, cache, previous=("an earlier hint",))
    assert client.calls == 3


def test_multi_call_strategies_are_cached_too():
    cache, client = HintCache(), CountingClient()
    hint(client, cache, strategy="self_check_ladder")
    calls = client.calls
    assert hint(client, cache, strategy="self_check_ladder").cached and client.calls == calls


def test_leaking_or_failed_hints_are_not_stored():
    cache = HintCache()
    leaky = CountingClient(reply=f"```sql\n{TASK.gold_sql}\n```")
    hint(leaky, cache)
    hint(leaky, cache)
    assert leaky.calls == 2 and len(cache) == 0


def test_cache_drops_the_oldest_entries():
    cache = HintCache(max_entries=2)
    for k in "abc":
        cache.put(k, {"x": k})
    assert cache.get("a") is None and cache.get("c") == {"x": "c"}


def test_without_cache_every_hint_calls_the_model():
    client = CountingClient()
    hint(client, None)
    hint(client, None)
    assert client.calls == 2


def test_daily_limit_per_student():
    limit, today = DailyHintLimit(2), date(2026, 12, 3)
    for _ in range(2):
        assert limit.allowed("anna", today)
        limit.record("anna", today)
    assert not limit.allowed("anna", today) and limit.left("anna", today) == 0
    assert limit.allowed("ben", today)                              # per student
    assert limit.allowed("anna", today + timedelta(days=1))         # new day, new hints


def test_limit_from_environment(monkeypatch):
    monkeypatch.setenv("SITT_HINTS_PER_DAY", "12")
    assert hints_per_day() == 12
    monkeypatch.setenv("SITT_HINTS_PER_DAY", "lots")
    assert hints_per_day() == 30
