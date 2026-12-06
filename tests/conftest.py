"""Settings for every test.

The tests must never reach the real shared database (Supabase): set the two settings to empty here,
before anything imports sitt. sitt.llm loads .env without overriding settings that already exist,
so the real values in .env are ignored. Tests of the shared store use a fake database instead
(see the `db` fixture in test_shared_store.py).
"""

import os

os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SECRET_KEY"] = ""
