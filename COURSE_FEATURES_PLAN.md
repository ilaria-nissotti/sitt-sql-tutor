# Plan: real UI, topics, exercise sheets and gamification

Status (2026-12-03): **Phase 1 (units) and Phase 3 (gamification, progress stored in the browser) are built**: `streamlit run scripts/sitt_app.py`. Next: shared database (leaderboard), exercise sheets step A. Scope: **SQL only** for now. Other question types from the course
(ER model, relational algebra, theory questions) come later, but the task model below already has room
for them.

Target design: `SQL Tutor – first design-selection.pdf` (pages Home, Practice, Theory, Game and
"Step through your query").

## What exists already

| Area | State |
|---|---|
| Practice page | `scripts/app.py` (testing UI) with task card, query editor with ①② marks, result comparison, tutor with hints, slide links |
| Real UI | Coded on a branch that is **not pushed yet**. This plan assumes it follows the design PDF |
| Hints | Code diagnosis (`sitt.diagnosis`) + strategies. `self_check_ladder` already matches the design's three hint levels: 1 what is wrong, 2 concept with slide reference, 3 structure of the query |
| Slides | Read locally in the browser, matched to 24 concepts (`data/concepts.json`). Python only gets numbers and concept ids |
| Tasks | 45 tasks: 15 practice (SwissData DB), 30 exam-style (Awards DB), each tagged with concepts |
| Missing | Topics/units and learning path, exercise sheets, progress, XP, streak, badges, leaderboard, Theory page, step-through view |

## Working rule until the real UI is available

The real UI branch is not pushed yet; we connect to it at the end (Phase 5). Until then, all new
logic goes into `src/sitt/` (shared code with tests), and `scripts/app.py` only wires it up. Then
porting to the real UI is mostly wiring, not rewriting.

## Phase 1: topics (units) and the learning path

The design groups the course into 12 units ("Unit 4 · Joins, Slides 155–160, 2 of 8 tasks").

**New file `data/units.json`**: each unit is a list of concepts we already have.

| Unit | Concepts |
|---|---|
| 1 SELECT and FROM | SELECT_BASICS |
| 2 WHERE and predicates | WHERE_FILTER, LIKE_PATTERN, IN_BETWEEN |
| 3 NULL values | NULL_HANDLING |
| 4 Joins | INNER_JOIN, OUTER_JOIN, SELF_JOIN |
| 5 Set operations and sorting | SET_OPERATIONS, ORDER_BY, DISTINCT, LIMIT |
| 6 Nested queries | SUBQUERY, CORRELATED_SUBQUERY, EXISTS |
| 7 Aggregate functions | AGGREGATES, COUNT_DISTINCT, CASE_WHEN |
| 8 GROUP BY and HAVING | GROUP_BY, HAVING |
| 9 Views and WITH | CTE, **VIEW** (new concept) |
| 10 Recursive queries | **RECURSIVE_CTE** (new concept) |
| 11 Changing data | DML |
| 12 Tables and constraints | DDL_KEYS |

- **Task → unit:** the highest unit among the task's concepts (a JOIN + GROUP BY task belongs to
  unit 8, because you need unit 8 to solve it). Computed, no manual tagging. An optional `Unit`
  column in the Excel file can override it.
- **Slide ranges per unit** ("Slides 155–160") come from the student's own slides: the slides where
  the unit's concepts are introduced. Computed locally like the rest; without slides, the cards show
  no slide range.
- **Pages:**
  - Home: learning path with 12 unit cards (status, progress bar, "x of y tasks").
  - Practice: "Unit 4 · Task 3 of 8", tasks easiest first.
  - Theory: topic list. For now it only shows the units and their slides; the chat comes later.
- **New module `src/sitt/units.py`:** load units, `unit_of(task)`, `tasks_in(unit)`,
  `slide_range(unit, slide_map)`. Pure functions with tests.

Decision needed: is the unit order fixed (as in the design), or should it follow the order of the
student's lectures? Recommendation: fixed order from `units.json`, because courses differ less in
the order of SQL topics than in slide numbering.

## Phase 2: official exercise sheets and exam-style questions

**Practice menu:** `By topic` (units) · `Exercise sheets` · `Exam-style`.

### Exercise sheets (e.g. Classwork 7)

**Assumption until the professor answers: the sheets are confidential**, like the slides. A sheet
then never leaves the student's laptop, which shapes everything below.

#### Step A (works even if sheets are confidential): upload a sheet, practise on generated data

Everything runs in the browser, like the slides:

1. **Read the sheet** (pdf.js): the schema lines (`student(studNo, name, semester)`), keys (first
   column, or underlined in the PDF), and the numbered exercises.
2. **Guess the links between tables** from column names: `attends.studNo` -> `student.studNo`, plus
   rules for names like `givenBy`/`worksfor` -> a person table. Shown to the student as a small
   schema diagram they can correct.
3. **Generate sample data that fits the exercises:**
   - values the exercises name (`persno = 2133`, "Professor Kant") are put into the data on purpose;
   - the tricky cases are added on purpose: ties, a student attending *all* lectures of someone,
     a chain of prerequisites, NULLs.
4. **Run queries in the browser** with sql.js (SQLite as WebAssembly): the data, the exercises and
   the student's queries stay on the laptop.

What a student gets in step A:
- "Run query" with results, schema and sample rows;
- code-based feedback that needs no reference solution: syntax errors, unknown columns, a missing
  join condition (row explosion), `= NULL`;
- **a correctness check only if they also upload the official solution** (compared in the browser);
- **AI hints only through a local model** (ollama). A cloud model would see the confidential exercise.

Limits of step A: no reference solution means no "correct / not correct" for most students. A local
AI model could write one, but gets the hard exercises wrong (division, recursive WITH), and a wrong
reference marks correct answers as wrong, which is worse than no check. The checker and diagnosis
also need a browser version (today they run in Python).

#### Step B (when the professor allows it): prepared sheets with full features

The team prepares each sheet once (about an hour per sheet with help): database, task texts and
reference solutions in `data/sql_sheet_tasks.xlsx` (same columns as the other task files, plus
`Sheet` and `Exercise`). Then checking, diagnosis, ladder hints, slide links and XP all work as for
the other tasks.

#### Useful for both steps: the `university` database

Classwork 7 uses the well-known university schema from the course textbook (student, professor,
assistant, lecture, attends, examines, requires). The schema and its example data are public, so a
`university` SQLite database with our own sample data is not confidential, even if the sheet is.
It goes into the app now; in step A, uploaded sheets with this schema can use it directly.

Classwork 7 is a good test, because it covers the hard units:

| Exercise | Needs | Unit |
|---|---|---|
| 1 Students per professor | join over 3 tables, COUNT(DISTINCT), GROUP BY | 8 |
| 2 Lecture with most students | aggregate + subquery (or ALL), ties | 6 / 8 |
| 3 Students attending all lectures of prof 2133 | relational division (NOT EXISTS ... NOT EXISTS, or counting) | 6 |
| 4 Colleagues relying on Kant's courses | recursive WITH over `requires` | 10 |

**Diagnosis additions:** several correct solutions are possible (division with NOT EXISTS *or* with
counting; MAX via subquery *or* `>= ALL`). The checker compares results, so it accepts all of them.
The diagnosis compares with one reference query, so these tasks get **several reference queries**
and the diagnosis uses the closest one. New rules: recursive WITH without the recursive join step,
division written as a plain join ("attends some" instead of "attends all").

### Exam-style

The 30 Awards tasks are already exam-style. They get the label and their own entry in the menu,
plus an **exam mode**: no hints, a time display without pressure (no XP for speed), and a result at
the end. Optional: mixed tasks across all units.

### Other question types (later, not now)

The task model gets a `kind` field (`sql` now; later e.g. `choice`, `relational_algebra`, `er`), so
non-SQL classwork can be added without changing the SQL part. Non-SQL exercises from the sheets are
listed as "not supported yet" instead of being dropped silently.

**Decision needed (important):** are the exercise sheets confidential? Until we know, we assume
yes and build step A plus the `university` database. Step B only once the professor agrees.

## Phase 3: progress and gamification (Home and Game pages)

Rules from the design, with the gaps filled in (to confirm):

| Event | XP |
|---|---|
| Solved without a hint | +50 |
| Solved with 1 hint | +30 |
| Solved with 2 / 3 hints | +20 / +10 (not in the design, proposal) |
| First task of the day (daily practice) | +20 |
| Unit mastered | +200 |
| "Check yourself" question (Theory) | +10 |
| Speed | no XP (as in the design) |

- **XP only the first time** a task is solved; no XP after viewing the reference solution, and
  "Reset task" doesn't give XP again.
- **Mastery:** a unit is mastered when 5 of its tasks are solved without a hint, or all of them if
  it has fewer ("Mastery: 2 of 5 tasks solved without a hint").
- **Streak:** days in a row with at least one solved task; one freeze day per month.
- **Level:** the current unit ("Level 4 · Joins").
- **Badges** in `data/badges.json`, each a rule type + parameter, so new ones need no code:
  - unit mastered (WHERE Pro, JOIN Master, …)
  - streak of n days (7-day streak)
  - n tasks in a row without a hint (No-hint hero)
  - n theory questions (Bookworm, once Theory exists)
  - all units mastered (Course finisher)
  - Badge texts show what's missing ("3 more join tasks without a hint").
- **New module `src/sitt/progress.py`:** progress is a list of events (task solved, hints used,
  date). XP, streak, mastery, level and badges are *computed* from the events by pure functions. That
  makes them easy to test and to change rules later without losing data.

### Where progress is stored: a shared database

The app runs centrally on Streamlit Cloud, so every student's laptop talks to the same server, and
the server writes to one shared database. That gives progress on any device and a leaderboard.

- **Database: Supabase** (free plan, Postgres, EU region Frankfurt). The access key is kept in the
  Streamlit Cloud secrets on the server, never in the browser. Alternatives: Neon (free Postgres)
  or a Google Sheet (simplest, but slow and fragile).
- **Identity without accounts:** on the first visit the browser creates a random ID, and the student
  picks a nickname. A short **recovery code** continues the progress on another laptop. An optional
  **class code** groups one course into one leaderboard.
- **Tables:** `players` (id, nickname, class code, created), `events` (player, task, hints used,
  solved at, XP), `badges` (player, badge, earned at). XP, streak and mastery are computed from the
  events (see `progress.py`), so rules can change later without losing data.
- **No cheating via the browser:** the server runs the answer check and awards the XP; the browser
  can't claim points.
- **Never stored:** anything from slides or sheets (no text, no slide numbers).
- **Without a database** (e.g. local development): the same code stores progress in the browser
  instead, without a leaderboard.

## Phase 4: leaderboard and study data (opt-in)

- Weekly leaderboard per class code: **opt-in, nicknames only** (as in the design), computed from the
  `events` table in the shared database (Phase 3).
- The same database can hold the anonymous hint data from the feedback-loop discussion: task, query,
  hint, diagnosed concepts, and whether the mistake was gone after the hint. **Never anything from
  the slides.**
- Needs: the professor's OK, a short privacy note in the app, and opt-in.

## Phase 5: connect to the real UI (when its branch is pushed)

1. Push the UI branch, then merge `origin/main` (changes `requirements.txt`) and `origin/Anja`
   (`gold_standard` strategy). Expect a conflict in `requirements.txt` (we need `streamlit>=1.67`).
2. Port the features from `scripts/app.py` into the real UI's Practice page. Most logic is already
   in `src/sitt/`, so this is mainly wiring:
   - slide upload (`sitt.slide_picker`), query editor with marks (`sitt.sql_editor`)
   - expected-result box, check messages, hint links with "Also:" slides
   - `self_check_ladder` + ollama-llama as defaults (`SITT_MODEL` / `SITT_STRATEGY` for deployment)
3. Keep `scripts/app.py` as the testing page (model/strategy pickers, prompt view) for the evaluation.

Done when: the real UI's Practice page does everything the testing page does, and all tests pass.

## Later (not in this plan's scope)

- **Theory chat** ("Answers come from the lecture slides only"). It has to read the slides, so with
  confidential slides it needs a **local** model (ollama or an in-browser model), never a cloud model.
  Until then: Theory shows the topics and links to the slides, without a chat.
- **"Step through your query"** (design pages 5–9). Feasible without AI: run the query step by step
  in SQLite (FROM → WHERE → GROUP BY → HAVING → SELECT) and show the rows after each step. Good
  learning value; a separate, larger feature.
- **"Ask about this task"** chat in Practice: possible with the existing hint pipeline, but needs
  rules so it doesn't hand out the solution.

## Order and rough effort

| Phase | Content | Effort |
|---|---|---|
| 1 | Units, learning path, practice by unit | 1-2 days |
| 2 | `university` DB + Classwork 7 tasks; sheet upload with generated data in the browser (step A) | 2-3 days, plus 3-4 days for step A |
| 3 | Progress, XP, streak, mastery, badges, shared database | 3-4 days |
| 4 | Leaderboard and study data (opt-in) | 1 day + approval |
| 5 | Connect to the real UI | 1-2 days, once the branch is pushed |

## Decisions needed before starting

1. Exercise sheets: confidential or not? (Assumed confidential until the professor answers.)
2. Who creates the free Supabase project (about 10 minutes) and puts the key into the Streamlit Cloud
   secrets? Plus a short privacy note and the professor's OK for storing nicknames and XP.
3. XP for 2 and 3 hints, and the mastery threshold (proposals above).
4. Gamification during the student test: on for everyone, or only for some students, so its effect
   can be compared? It can influence how students use hints, which matters for the paper.
5. Push the UI branch when it's ready (Phase 5).
