"""The tests run without the real shared database, even when .env has its settings (see conftest.py)."""

import sitt.llm  # noqa: F401  (loads .env)
from sitt import shared_store


def test_tests_never_use_the_real_database():
    assert not shared_store.enabled()
