"""Tests for the lecture-slide integration: concept list, task tags, diagnosis concepts,
the check on what the browser sends (sitt.slides.validate) and SlideMap.

No browser, no slides: the browser's message is written by hand here.
"""

import re
from pathlib import Path

import pytest

from sitt.concepts import (concept_ids, detect_in_sql, get_concept, load_concepts, parse_concept_list)
from sitt.diagnosis import diagnose
from sitt.slides import SlideMapError, format_slides, validate
from sitt.tasks import Task, load_tasks

ROOT = Path(__file__).resolve().parents[1]


def _payload(lectures=(10, 12), hits=()):
    return {"v": 1, "lectures": list(lectures), "hits": [list(h) for h in hits]}


def _task(task_id, concepts, difficulty=3):
    return Task(id=task_id, source="practice", db_id="swissdata", number=1, text="t", topic="",
                difficulty=difficulty, gold_sql="SELECT 1", expected_summary="", concepts=tuple(concepts))


# --------------------------------------------------------------------------- concept list

def test_concept_list_is_consistent():
    concepts = load_concepts()
    assert len(concepts) >= 20
    assert all(c.card and c.name for c in concepts)
    assert len(concept_ids()) == len(concepts)


def test_concept_patterns_are_valid_in_python():
    for c in load_concepts():
        for p in c.slide + c.sql:
            re.compile(p)


def test_detect_in_sql():
    sql = "SELECT d, COUNT(DISTINCT e) FROM t JOIN u ON t.a = u.a GROUP BY d HAVING COUNT(*) > 2"
    found = detect_in_sql(sql)
    assert {"SELECT_BASICS", "AGGREGATES", "COUNT_DISTINCT", "GROUP_BY", "HAVING", "INNER_JOIN"} <= set(found)
    assert "OUTER_JOIN" not in found
    assert "OUTER_JOIN" in detect_in_sql("SELECT * FROM a LEFT JOIN b ON a.x = b.x")
    assert "SELF_JOIN" in detect_in_sql("SELECT * FROM emp e JOIN emp m ON e.boss = m.id")
    assert "EXISTS" in detect_in_sql("SELECT * FROM a WHERE NOT EXISTS (SELECT 1 FROM b)")


def test_parse_concept_list():
    assert parse_concept_list("group_by, HAVING;GROUP_BY") == ("GROUP_BY", "HAVING")
    with pytest.raises(ValueError, match="unknown concept"):
        parse_concept_list("GROUP_BY, NOT_A_CONCEPT")


def test_every_task_has_known_concepts():
    for task in load_tasks():
        assert task.concepts, task.id
        assert set(task.concepts) <= concept_ids(), task.id


# --------------------------------------------------------------------------- diagnosis

def test_rule_findings_carry_their_concept():
    findings = diagnose("SELECT d FROM t GROUP BY d HAVING COUNT(*) > 2",
                        "SELECT d FROM t WHERE COUNT(*) > 2 GROUP BY d")
    assert findings[0].concept_id == "HAVING"


def test_clause_findings_get_a_concept():
    findings = diagnose("SELECT a FROM t ORDER BY a DESC", "SELECT a FROM t ORDER BY a")
    assert any(f.concept_id == "ORDER_BY" for f in findings)


def test_where_finding_about_a_subquery_is_about_the_subquery():
    gold = "SELECT name FROM e WHERE salary > (SELECT AVG(salary) FROM e)"
    student = "SELECT name FROM e WHERE salary > 5000"
    assert any(f.concept_id == "SUBQUERY" for f in diagnose(gold, student))


P3_GOLD = ("SELECT first_name, last_name, job_title, salary_chf FROM employees "
           "WHERE salary_chf IS NULL OR job_title LIKE '%Manager%'")


def test_a_correct_part_doesnt_decide_the_concept():
    """'salary_chf IS NULL' is right in both queries; only the missing LIKE differs."""
    student = ("SELECT first_name, last_name, job_title, salary_chf FROM employees "
               "WHERE job_title = 'Manager' OR salary_chf IS NULL")
    assert [f.concept_id for f in diagnose(P3_GOLD, student)] == ["LIKE_PATTERN"]


def test_like_without_wildcard_is_named():
    student = ("SELECT first_name, last_name, job_title, salary_chf FROM employees "
               "WHERE job_title LIKE 'Manager' OR salary_chf IS NULL")
    findings = diagnose(P3_GOLD, student)
    assert findings[0].concept_id == "LIKE_PATTERN"
    assert "wildcard" in findings[0].message


def test_second_mistake_in_the_same_clause_is_kept():
    """'= NULL' (a rule) and a missing LIKE are both in WHERE: both must be found."""
    student = "SELECT first_name, last_name FROM employees WHERE job_title = 'Manager' OR salary_chf = NULL"
    concepts = [f.concept_id for f in diagnose(P3_GOLD, student)]
    assert concepts[0] == "NULL_HANDLING"
    assert "LIKE_PATTERN" in concepts and "SELECT_BASICS" in concepts


def test_hint_links_follow_what_the_hint_talks_about():
    from sitt.concepts import order_for_hint
    mistakes = ["NULL_HANDLING", "SELECT_BASICS", "LIKE_PATTERN"]
    task = ["LIKE_PATTERN", "NULL_HANDLING", "WHERE_FILTER"]
    hint1 = "When comparing a column to NULL, you should use the IS NULL or IS NOT NULL operators instead of =."
    hint2 = "Let's take a closer look at the SELECT clause. You're selecting only two columns, but the task asks for four."
    hint3 = ("Let's take another look at the WHERE clause. The second condition is checking for a specific job title, "
             "whereas the task asks for any job title containing 'Manager'.")
    assert order_for_hint(hint1, mistakes, task)[0] == "NULL_HANDLING"
    assert order_for_hint(hint2, mistakes, task)[0] == "SELECT_BASICS"
    # Hint 3 names neither LIKE nor NULL; its own query only had the LIKE mistake left:
    assert order_for_hint(hint3, ["LIKE_PATTERN"], task)[0] == "LIKE_PATTERN"   # not the generic WHERE slide


def test_all_diagnosis_concepts_are_known():
    for task in load_tasks():
        for wrong in task.wrong_answers:
            for f in diagnose(task.gold_sql, wrong.sql, task.text):
                assert f.concept_id == "" or f.concept_id in concept_ids(), (task.id, f)


# --------------------------------------------------------------------------- validate(): what the browser may send

def test_validate_accepts_numbers_and_concept_ids():
    m = validate(_payload(hits=[(1, 3, "GROUP_BY", 5, 1), (2, 7, "HAVING", 2, 0)]))
    assert m.lectures == 2 and m.total_slides == 22
    assert m.concepts_found() == {"GROUP_BY", "HAVING"}


@pytest.mark.parametrize("payload", [
    "not a dict",
    {"v": 1, "lectures": [3]},                                                       # missing key
    {"v": 1, "lectures": [3], "hits": [], "text": "slide text"},                     # extra key
    {"v": 2, "lectures": [3], "hits": []},                                           # unknown version
    {"v": 1, "lectures": ["Lecture 1"], "hits": []},                                 # text instead of a count
    {"v": 1, "lectures": [3], "hits": [[1, 1, "SELECT * FROM secret", 3, 1]]},       # text instead of an id
    {"v": 1, "lectures": [3], "hits": [[1, 1, "GROUP_BY", 3, 1, "title text"]]},    # extra field
    {"v": 1, "lectures": [3], "hits": [[1, 9, "GROUP_BY", 3, 1]]},                   # slide doesn't exist
    {"v": 1, "lectures": [3], "hits": [[2, 1, "GROUP_BY", 3, 1]]},                   # lecture doesn't exist
    {"v": 1, "lectures": [3], "hits": [[1, 1, "GROUP_BY", "3", 1]]},                 # score as text
    {"v": 1, "lectures": [3], "hits": [[1, 1, "GROUP_BY", 3, True]]},                # bool flag
    {"v": 1, "lectures": [3], "hits": [{"lecture": 1}]},                             # wrong hit shape
])
def test_validate_rejects_anything_else(payload):
    with pytest.raises(SlideMapError):
        validate(payload)


def test_rejection_message_never_contains_the_sent_value():
    with pytest.raises(SlideMapError) as info:
        validate(_payload(lectures=[3], hits=[(1, 1, "Confidential slide sentence", 3, 1)]))
    assert "Confidential" not in str(info.value)


# --------------------------------------------------------------------------- SlideMap

@pytest.fixture
def slide_map():
    return validate(_payload(lectures=(20, 20, 20), hits=[
        (1, 1, "GROUP_BY", 2, 0),        # agenda slide: mentioned once, no title
        (1, 4, "SELECT_BASICS", 6, 1),
        (1, 9, "WHERE_FILTER", 6, 1),
        (2, 3, "GROUP_BY", 6, 1),        # the real introduction
        (2, 3, "AGGREGATES", 4, 1),
        (2, 8, "HAVING", 6, 1),
        (2, 15, "HAVING", 3, 0),
        (3, 5, "SUBQUERY", 6, 1),
        (3, 6, "GROUP_BY", 3, 0),
    ]))


def test_intro_prefers_titled_slides_over_agenda_mentions(slide_map):
    assert slide_map.intro("GROUP_BY") == (2, 3)
    assert slide_map.intro("HAVING") == (2, 8)
    assert slide_map.intro("CTE") is None


def test_intro_prefers_a_lecture_full_of_examples_over_a_late_title():
    """SELECT used on many slides of lecture 4 (no title says 'SELECT'), a slide titled 'Select' in lecture 11."""
    hits = [(4, s, "SELECT_BASICS", 3, 0) for s in (5, 6, 9, 12)] + [(1, 2, "SELECT_BASICS", 2, 0),
                                                                    (11, 5, "SELECT_BASICS", 6, 1)]
    m = validate(_payload(lectures=[20] * 11, hits=hits))
    assert m.intro("SELECT_BASICS") == (4, 5)


def test_intro_without_title_uses_strong_mentions():
    m = validate(_payload(lectures=(10, 10), hits=[(1, 2, "LIKE_PATTERN", 2, 0), (2, 4, "LIKE_PATTERN", 3, 0)]))
    assert m.intro("LIKE_PATTERN") == (2, 4)


def test_introduced_in_and_covered(slide_map):
    assert slide_map.introduced_in(2) == ["AGGREGATES", "GROUP_BY", "HAVING"]
    assert slide_map.covered_up_to(1) == {"SELECT_BASICS", "WHERE_FILTER"}
    assert "SUBQUERY" in slide_map.covered_up_to(3)


def test_tasks_for_lecture(slide_map):
    easy = _task("A", ["SELECT_BASICS", "WHERE_FILTER"], difficulty=1)
    grouped = _task("B", ["SELECT_BASICS", "GROUP_BY", "HAVING"], difficulty=4)
    grouped_easy = _task("C", ["GROUP_BY", "AGGREGATES"], difficulty=2)
    nested = _task("D", ["SUBQUERY", "GROUP_BY"])
    not_taught = _task("E", ["CTE", "GROUP_BY"])
    incidental = _task("F", ["WHERE_FILTER", "INTEGER_DIVISION"])     # not in slides, but incidental
    tasks = [easy, grouped, grouped_easy, nested, not_taught, incidental]
    assert [t.id for t in slide_map.tasks_for_lecture(tasks, 1)] == ["A", "F"]
    assert [t.id for t in slide_map.tasks_for_lecture(tasks, 2)] == ["C", "B"]   # easiest first
    assert [t.id for t in slide_map.tasks_for_lecture(tasks, 3)] == ["D"]
    assert slide_map.task_lecture(not_taught) is None


def test_task_slides_and_link(slide_map):
    task = _task("B", ["SELECT_BASICS", "GROUP_BY", "HAVING"])
    assert slide_map.task_slides(task, 2) == [(2, 3), (2, 8)]
    assert format_slides(slide_map.task_slides(task, 2)) == "Lecture 2, slides 3, 8"
    assert slide_map.link_for(["CTE", "HAVING", "GROUP_BY"]) == ("HAVING", 2, 8)
    assert slide_map.link_for(["CTE"]) is None


def test_format_slides_several_lectures():
    assert format_slides([(1, 4), (2, 3)]) == "Lecture 1, slide 4; Lecture 2, slide 3"


# --------------------------------------------------------------------------- privacy guards

def test_no_streamlit_file_uploader_in_the_app():
    """Slides must be opened by the browser component, never uploaded to the server."""
    for path in list((ROOT / "scripts").glob("*.py")) + list((ROOT / "src" / "sitt").rglob("*.py")):
        assert not re.search(r"file_uploader\s*\(", path.read_text(encoding="utf-8")), path


def test_component_sends_only_the_payload():
    """The browser code calls setState in exactly one place, with the slide-map payload."""
    js = (ROOT / "src" / "sitt" / "components" / "slide_picker.js").read_text(encoding="utf-8")
    calls = re.findall(r"S\.setState\(([^)]*)\)", js)
    assert calls == ['"slide_map", S.payload']
    assert "fetch(" not in js and "XMLHttpRequest" not in js and "sendBeacon" not in js
    matcher = (ROOT / "src" / "sitt" / "components" / "slide_matcher.js").read_text(encoding="utf-8")
    assert "fetch(" not in matcher and "import" not in matcher


def test_all_scripts_compile():
    """Streamlit pages aren't imported by other tests, so a syntax error there would go unnoticed."""
    import py_compile
    for path in (ROOT / "scripts").glob("*.py"):
        py_compile.compile(str(path), doraise=True)


def test_concept_card_lookup():
    assert "HAVING" in get_concept("HAVING").card


# --------------------------------------------------------------------------- #
# E29 example: "UPDATE Ranking SET award = 'NoAward' WHERE MID = MID"
# --------------------------------------------------------------------------- #

E29_STUDENT = "UPDATE Ranking SET award = 'NoAward' WHERE MID = MID;"


def _bank_task(task_id):
    from sitt.tasks import load_tasks
    return next(t for t in load_tasks() if t.id == task_id)


def test_column_compared_with_itself_is_explained():
    t = _bank_task("E29")
    findings = diagnose(t.gold_sql, E29_STUDENT, t.text)
    assert "compares MID with itself" in findings[0].message
    assert "changes every row" in findings[0].message
    assert [f.concept_id for f in findings[1:]] == ["SUBQUERY", "SUBQUERY"]   # the lookups are still found


def test_join_condition_between_two_tables_is_not_flagged():
    findings = diagnose("SELECT a.x FROM a JOIN b ON a.id = b.id", "SELECT a.x FROM a JOIN b ON a.id = b.id WHERE 1")
    assert not any("with itself" in f.message for f in findings)


def test_second_hint_moves_on_to_a_slide_not_shown_yet():
    from sitt.concepts import order_for_hint
    mistakes = ["WHERE_FILTER", "SUBQUERY"]
    task = ["DML", "SUBQUERY", "WHERE_FILTER"]
    hint1 = "Your condition in the WHERE clause is comparing the MID to itself, which doesn't make sense."
    hint2 = ("Let's take a closer look at the condition in your WHERE clause. Think about how you can filter "
             "the results to only include the ceremonies held in 2022.")
    assert order_for_hint(hint1, mistakes, task)[0] == "WHERE_FILTER"
    assert order_for_hint(hint2, mistakes, task, ["WHERE_FILTER"])[0] == "SUBQUERY"
    # A hint that names a specific concept still wins, even if it was linked before:
    assert order_for_hint("Use a subquery to find the MID.", mistakes, task, ["SUBQUERY"])[0] == "SUBQUERY"


def test_dml_check_says_how_many_rows_change():
    from sitt.checker import check_query
    msg = check_query(_bank_task("E29"), E29_STUDENT).message
    assert "changed 37 rows in Ranking (column Award)" in msg
    assert "changes 1 row in Ranking (column Award)" in msg


# P2: "SELECT category FROM products" (DISTINCT missing)

def test_missing_distinct_is_named_and_checked():
    from sitt.checker import check_query
    t = _bank_task("P2")
    findings = diagnose(t.gold_sql, "SELECT category FROM products;", t.text)
    assert [f.concept_id for f in findings] == ["DISTINCT"]
    wrong_column = diagnose(t.gold_sql, "SELECT name FROM products", t.text)
    assert [f.concept_id for f in wrong_column] == ["DISTINCT", "SELECT_BASICS"]   # both mistakes kept
    assert "appear more than once" in check_query(t, "SELECT category FROM products;").message


# P3 with two mistakes: "WHERE job_title = 'Manager' OR salary_chf = 'null'"

P3_TWO = ("SELECT first_name, last_name, job_title, salary_chf FROM employees "
          "WHERE job_title = 'Manager' OR salary_chf = 'null';")


def test_two_mistakes_in_one_or_are_both_found_and_marked():
    from sitt.diagnosis import numbered_problems
    t = _bank_task("P3")
    problems = numbered_problems(P3_TWO, diagnose(t.gold_sql, P3_TWO, t.text))
    by_concept = {c.concept_id: sym for sym, c in problems}
    assert by_concept == {"LIKE_PATTERN": "①", "NULL_HANDLING": "②"}     # ① is the first mark from the left
    texts = " ".join(f.message for _, f in problems)
    assert "the text 'null'" in texts and "exactly 'Manager'" in texts


def test_slide_patterns_ignore_english_like_and_passing_nulls():
    import re
    from sitt.concepts import get_concept

    def hits(cid, text):
        return sum(len(re.findall(p, text, re.I)) for p in get_concept(cid).slide)
    assert hits("LIKE_PATTERN", "Can be used in the from clause like any other relation") == 0
    assert hits("LIKE_PATTERN", "where name like ’%Manager%’") > 0
    assert hits("NULL_HANDLING", "Adds the newly created tuple (123456, 'Kossmann', NULL)") == 0
    assert hits("NULL_HANDLING", "where salary is null") > 0


# Marks in the editor

def test_order_by_asc_is_the_default():
    t = _bank_task("P1")
    findings = diagnose(t.gold_sql, "SELECT company_name, city FROM customers WHERE country = 'CH' "
                                    "ORDER BY company_name", t.text)
    assert findings == []


def test_mark_lands_in_the_clause_of_the_mistake():
    from sitt.diagnosis import locate
    t = _bank_task("P1")
    q = "SELECT company_name, city FROM customers WHERE country = 'CH' ORDER BY city"
    marks = locate(q, diagnose(t.gold_sql, q, t.text))
    assert [(q[s:e], s > q.index("ORDER BY")) for s, e, _ in marks] == [("city", True)]   # not the one in SELECT


def test_editor_marks_use_javascript_positions():
    from sitt.sql_editor import js_index
    text = "SELECT '😀' AS x WHERE a = NULL"
    assert js_index(text, text.index("a = NULL")) == text.index("a = NULL") + 1   # the emoji is 2 UTF-16 units


def test_editor_sends_only_the_query_text():
    from pathlib import Path
    js = (Path(__file__).parents[1] / "src/sitt/components/sql_editor.js").read_text(encoding="utf-8")
    code = " ".join(line for line in js.splitlines() if not line.strip().startswith("//"))
    assert code.count("setStateValue(") == 1 and 'setStateValue("value", input.value)' in js
    assert not re.search(r"\bfetch\s*\(|XMLHttpRequest|sendBeacon", js)


# The ladder per mistake (P3: hint 1 about both mistakes, the student only changes 'null' to = NULL)

def _ladder_ctx(sql, history):
    from sitt.checker import check_query
    from sitt.strategies.common import HintContext
    t = _bank_task("P3")
    return HintContext(task=t, student_sql=sql, check=check_query(t, sql),
                       previous_hints=tuple("earlier hint" for _ in history), previous_problems=tuple(history))


def test_ladder_first_hint_covers_every_mistake_at_level_1():
    from sitt.strategies import self_check_ladder as ladder
    items, fixed = ladder.plan(_ladder_ctx(P3_TWO, []))
    assert [(i.symbol, i.finding.concept_id, i.level) for i in items] == [
        ("①", "LIKE_PATTERN", 1), ("②", "NULL_HANDLING", 1)]
    assert fixed == []


def test_ladder_keeps_an_unfixed_mistake_and_goes_one_step_further():
    from sitt.strategies import self_check_ladder as ladder
    second = ("SELECT first_name, last_name, salary_chf, job_title FROM employees "
              "WHERE salary_chf = NULL OR job_title = 'Manager';")      # 'null' -> = NULL: still the NULL mistake
    items, fixed = ladder.plan(_ladder_ctx(second, [("NULL_HANDLING", "LIKE_PATTERN")]))
    assert {i.finding.concept_id: i.level for i in items} == {"NULL_HANDLING": 2, "LIKE_PATTERN": 2}
    assert fixed == []
    assert "level 2" in ladder.problems_block(_ladder_ctx(second, [("NULL_HANDLING", "LIKE_PATTERN")]))


def test_ladder_names_what_was_fixed():
    from sitt.strategies import self_check_ladder as ladder
    third = ("SELECT first_name, last_name, salary_chf, job_title FROM employees "
             "WHERE salary_chf IS NULL OR job_title = 'Manager';")
    ctx = _ladder_ctx(third, [("NULL_HANDLING", "LIKE_PATTERN"), ("NULL_HANDLING", "LIKE_PATTERN")])
    items, fixed = ladder.plan(ctx)
    assert [(i.finding.concept_id, i.level) for i in items] == [("LIKE_PATTERN", 3)]
    assert fixed == ["NULL_HANDLING"]
    assert "Fixed since the last hint" in ladder.problems_block(ctx)


def test_ladder_rejects_a_hint_that_leaves_out_a_marked_mistake():
    from sitt.strategies import self_check_ladder as ladder
    ctx = _ladder_ctx(P3_TWO, [])
    assert "②" in ladder.missing_symbols(ctx, "In ①, you only find titles that are exactly 'Manager'.")
    assert ladder.missing_symbols(ctx, "In ①, the title must match exactly. In ②, you compare with text.") == ""


def test_ladder_prompt_rules():
    from sitt.checker import check_query
    from sitt.strategies import self_check_ladder as ladder
    from sitt.strategies.common import HintContext
    assert "unless the analysis names it" in ladder.INSTRUCTIONS
    t = _bank_task("E29")
    system = ladder.build_messages(HintContext(task=t, student_sql=E29_STUDENT,
                                               check=check_query(t, E29_STUDENT)))[0]["content"]
    assert "which rows get changed" in system      # E29 is an UPDATE task



# Choosing the slide that explains a concept best

def test_best_slide_is_the_one_with_most_evidence_and_alternatives_follow():
    m = validate({"v": 1, "lectures": [20], "hits": [
        [1, 2, "NULL_HANDLING", 2, 0],     # a passing use
        [1, 5, "NULL_HANDLING", 5, 1],     # title + examples: the explanation
        [1, 9, "NULL_HANDLING", 3, 0],
        [1, 12, "NULL_HANDLING", 2, 0]]})
    assert m.intro("NULL_HANDLING") == (1, 5)
    assert m.alternatives("NULL_HANDLING") == [(1, 2), (1, 9)]    # next best (score 3, then the earlier 2)


def test_slides_are_matched_again_when_the_rules_change():
    from pathlib import Path
    js = (Path(__file__).parents[1] / "src/sitt/components/slide_picker.js").read_text(encoding="utf-8")
    assert "S.matchedWith !== S.conceptsKey" in js and "S.matchedWith = S.conceptsKey" in js


# Rules version and example slides

def test_results_from_older_rules_are_rejected():
    payload = {"v": 2, "r": "aaaaaaaa", "lectures": [3], "hits": [[1, 2, "GROUP_BY", 3, 1, 1]]}
    assert validate(payload, rules="aaaaaaaa").hits[0].example is True
    with pytest.raises(SlideMapError, match="Reload the page"):
        validate(payload, rules="bbbbbbbb")
    with pytest.raises(SlideMapError, match="Reload the page"):
        validate(_payload([3], [(1, 2, "GROUP_BY", 3, 1)]), rules="aaaaaaaa")   # the old format


def test_hint_links_prefer_slides_with_an_example():
    m = validate({"v": 2, "r": "aaaaaaaa", "lectures": [20], "hits": [
        [1, 17, "NULL_HANDLING", 5, 1, 0],    # title + text about NULL
        [1, 16, "NULL_HANDLING", 4, 1, 1]]})  # a query with IS NULL
    assert m.intro("NULL_HANDLING") == (1, 17)          # where it is introduced (task card)
    assert m.explain("NULL_HANDLING") == (1, 16)        # what a hint links to: the example
    assert m.link_for(["NULL_HANDLING"]) == ("NULL_HANDLING", 1, 16)
    assert m.alternatives("NULL_HANDLING") == [(1, 17)]


def test_no_invisible_control_characters_in_sources():
    """A shell once turned a regex \b into a backspace character; it broke matching without an error."""
    from pathlib import Path
    root = Path(__file__).parents[1]
    files = [*root.glob("src/sitt/**/*.py"), *root.glob("src/sitt/components/*"), *root.glob("scripts/*.py"),
             root / "data/concepts.json"]
    bad = [str(f.relative_to(root)) for f in files if f.is_file()
           and any(ch in f.read_text(encoding="utf-8") for ch in "\x00\x07\x08\x0b\x0c")]
    assert bad == []


# B4: "WHERE department = Sales" (text value without quotes)

def test_text_value_without_quotes_is_explained_and_marked():
    from sitt.checker import check_query
    from sitt.diagnosis import locate
    t = _bank_task("B4")
    q = "SELECT first_name, last_name FROM employees WHERE department = Sales;"
    findings = diagnose(t.gold_sql, q, t.text)
    assert len(findings) == 1 and "has no quotes" in findings[0].message     # one problem, not two
    assert [q[s:e] for s, e, _ in locate(q, findings)] == ["department = Sales"]
    assert "Is it a text value? Then it needs single quotes" in check_query(t, q).message


def test_column_compared_with_column_is_not_called_unquoted_text():
    findings = diagnose("SELECT a FROM t JOIN u ON t.x = u.y WHERE t.kind = 'A'",
                        "SELECT a FROM t JOIN u ON t.x = u.y WHERE t.kind = 'B'")
    assert not any("has no quotes" in f.message for f in findings)
