"""The student app (Home, Practice, Theory, Game) runs, and solving a task gives XP everywhere.

Uses Streamlit's test runner (no browser). The browser storage of the profile is not part of
this; it was checked in a real browser.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from sitt.tasks import get_task

APP = str(Path(__file__).resolve().parents[1] / "scripts" / "sitt_app.py")
PAGES = ["sitt_pages/home.py", "sitt_pages/practice.py", "sitt_pages/theory.py", "sitt_pages/game.py"]


@pytest.fixture
def app():
    return AppTest.from_file(APP, default_timeout=120).run()


def texts(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_every_page_renders(app):
    assert not app.exception
    for page in PAGES:
        app.switch_page(page).run()
        assert not app.exception, (page, [e.value for e in app.exception])


def test_solving_a_task_gives_xp_on_every_page(app):
    app.switch_page("sitt_pages/practice.py").run()
    task_id = app.session_state["practice_task"]
    assert task_id == "B1"                                   # a new student starts with the first task
    # The editor is a browser component; put the query into the task's state instead of typing it.
    app.session_state["tasks"] = {task_id: {"sql": get_task(task_id).gold_sql, "run": None, "check": None,
                                            "checked_sql": "", "hints": []}}
    app.run()
    next(b for b in app.button if b.label == "Check answer").click().run()
    assert not app.exception
    page = texts(app)
    assert "+50 XP · Solved B1 without a hint" in page and "+20 XP · Daily practice" in page
    assert "70 XP" in page                                   # top bar
    app.switch_page("sitt_pages/game.py").run()
    page = texts(app)
    assert "1 day" in page and "First query" in page and "Earned · Solve your first task" in page
    app.switch_page("sitt_pages/home.py").run()
    assert "Task 2 of 3. You have solved 1 task in this unit without a hint." in texts(app)
