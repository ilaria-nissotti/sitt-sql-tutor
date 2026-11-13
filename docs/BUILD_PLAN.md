# SITT Build Plan

How we build SITT with a team of one or two people. The idea is to get one thin version working end to end first, then grow it.

## Core design decision

- **Checking is deterministic, with no LLM.** We run the student's query and the gold solution against the sample database and compare the result sets. Row order is ignored unless the task requires `ORDER BY`.
- **The LLM only writes hints.** It gets the task, the schema, the student's query, and the error message or the difference between the student's rows and the expected rows. It never decides whether an answer is correct.

## Steps

### 1. Hint loop in a script, no UI (day 1–2)

- Create a SQLite database with 3–4 tables (for example `students`, `courses`, `enrollments`, `grades`).
- Write 3 tasks, each with a gold query.
- Write a function that:
  1. runs the student's query,
  2. compares its result to the gold result,
  3. on a wrong answer, calls the LLM with one hint prompt.
- Try it from the terminal with a few wrong queries we write ourselves.

**Goal:** find out early whether the hints are any good and whether the model leaks the solution.

### 2. Hint ladder and leak guard (day 3)

- Pass a hint level into the prompt:
  1. **Nudge:** which concept to think about.
  2. **Locate:** which clause is wrong.
  3. **Explain:** why it's wrong, with a small example on a different table.
  4. **Scaffold:** a query skeleton with blanks, never the full query.
- **Leak guard:** extract any SQL from the hint and run it. If it reproduces the gold result, reject the hint and generate a new one.

### 3. Streamlit UI (1 day)

- The page shows the task description, a query input box, **Run** and **Hint** buttons, a results table, and a hint counter.
- This is a demo we can show.

### 4. Small evaluation set (ongoing, start early)

- Start with about 20 wrong queries covering common mistakes:
  - missing `GROUP BY`
  - `WHERE` vs. `HAVING`
  - wrong join type or join condition
  - NULL handling
  - missing `DISTINCT`
- Compare 2–3 prompt variants (for example zero-shot, few-shot, diagnose first and then hint).
- Record the results in a table:
  - **leak rate:** how often a hint reveals the solution
  - **hint correctness:** whether it points at the real bug
  - **level adherence:** whether a level-1 hint stays vague

This is the main seminar content, so it should not be left to the end.

### 5. Extras, only if time allows

- More tasks and topics.
- A short theory snippet per topic.
- XP and streaks kept in session state.

## Shortcuts for a small team

- No accounts, no separate backend, no complex deployment. Run Streamlit locally or on Streamlit Community Cloud.
- Write our own tasks instead of waiting for permission to use UZH course material. We can swap that material in later.
- Keep the evaluation small but honest: 20–30 cases with clear metrics beat 200 sloppy ones.
- With two people, one person builds (app and query checker) and the other evaluates (prompts, dataset, ratings).

## Structure

Keep it flat and only add a file when it's needed:

```
db.py        # practice database + answer checking   (done)
hints.py     # hint prompt, LLM call, leak guard     (step 1-2)
app.py       # Streamlit UI                          (step 3)
eval.py      # compares prompt variants              (step 4)
```

Split into folders only if a file gets too long to work with comfortably.
