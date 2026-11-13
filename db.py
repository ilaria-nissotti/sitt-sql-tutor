"""SITT practice database and answer checking.

The database is a small university with three tables:
  students     - who is studying
  courses      - what can be taken
  enrollments  - which student takes which course, and their grade

This is enough for every core SQL topic: SELECT/WHERE (one table),
JOIN (two tables), many-to-many joins and GROUP BY (all three).

A few rows are edge cases on purpose, because they make common mistakes
visible: Giulia takes no course, nobody takes Linear Algebra, and one grade
is still missing (NULL).

Try it:  python db.py
"""

import sqlite3
from collections import Counter

SCHEMA = """
CREATE TABLE students (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,
    program TEXT NOT NULL
);

CREATE TABLE courses (
    id      INTEGER PRIMARY KEY,
    title   TEXT NOT NULL,
    credits INTEGER NOT NULL
);

CREATE TABLE enrollments (
    student_id INTEGER REFERENCES students(id),
    course_id  INTEGER REFERENCES courses(id),
    grade      REAL,                -- 1 to 6, NULL = not graded yet
    PRIMARY KEY (student_id, course_id)
);

INSERT INTO students VALUES
    (1, 'Anna',   'Informatics'),
    (2, 'Ben',    'Economics'),
    (3, 'Chiara', 'Informatics'),
    (4, 'David',  'Economics'),
    (5, 'Giulia', 'Informatics');   -- takes no course

INSERT INTO courses VALUES
    (1, 'Databases',          6),
    (2, 'Statistics',         3),
    (3, 'Prompt Engineering', 3),
    (4, 'Linear Algebra',     3);   -- nobody takes it

INSERT INTO enrollments VALUES
    (1, 1, 5.5), (1, 3, 6.0),
    (2, 1, 4.0), (2, 2, NULL),      -- Ben's Statistics grade is missing
    (3, 1, 4.5), (3, 3, 5.0),
    (4, 2, 4.5);
"""


def new_database():
    """Return a fresh in-memory copy of the database.

    Every student session gets its own copy, and only reading queries
    (SELECT) are allowed, so nothing can be deleted or changed.
    """
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    read_only = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    conn.set_authorizer(
        lambda action, *_: sqlite3.SQLITE_OK if action in read_only else sqlite3.SQLITE_DENY
    )
    return conn


def check_query(student_sql, gold_sql):
    """Compare a student's query with the correct (gold) query.

    Returns a dict with:
      correct  - True/False
      reason   - short explanation
      missing  - rows the student should have returned but didn't
      extra    - rows the student returned that shouldn't be there
    Row order and column names are ignored.
    """
    conn = new_database()
    expected = conn.execute(gold_sql).fetchall()
    try:
        got = conn.execute(student_sql).fetchall()
    except (sqlite3.Error, sqlite3.Warning) as error:
        return {"correct": False, "reason": f"Error: {error}", "missing": [], "extra": []}
    finally:
        conn.close()

    missing = list((Counter(expected) - Counter(got)).elements())
    extra = list((Counter(got) - Counter(expected)).elements())
    if not missing and not extra:
        return {"correct": True, "reason": "Correct!", "missing": [], "extra": []}
    return {
        "correct": False,
        "reason": f"Expected {len(expected)} rows, got {len(got)}.",
        "missing": missing,
        "extra": extra,
    }


if __name__ == "__main__":
    # Task: "List every student and how many courses they take."
    gold = """
        SELECT s.name, COUNT(e.course_id)
        FROM students s LEFT JOIN enrollments e ON e.student_id = s.id
        GROUP BY s.id
    """
    attempts = {
        "correct":           gold,
        "INNER JOIN":        "SELECT s.name, COUNT(*) FROM students s JOIN enrollments e "
                             "ON e.student_id = s.id GROUP BY s.id",
        "syntax error":      "SELEC name FROM students",
        "tries to delete":   "DELETE FROM students",
    }
    for label, sql in attempts.items():
        result = check_query(sql, gold)
        print(f"{label:16} -> {result['reason']}  missing={result['missing']} extra={result['extra']}")
