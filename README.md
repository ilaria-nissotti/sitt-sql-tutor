# SITT: SQL Intelligent Tutoring Tool

SITT is an AI-powered tutor that helps students learn SQL. A student gets a task, writes a query, and SITT checks it. If the query is wrong, an LLM writes a **hint, not the solution**, so the student can find the mistake on their own.

> **Status:** Work in progress. Group project for the UZH course *Prompt Engineering: Innovation through Generative AI* (Prof. Dr. Thiemo Wambsganss, autumn 2026).

**Contents:** [How it works](#how-it-works) · [Project structure](#project-structure) · [Setup](#setup) · [Testing single tasks in the browser](#testing-single-tasks-in-the-browser) · [Using the tutor (terminal)](#using-the-tutor-terminal) · [Evaluating prompting strategies](#evaluating-prompting-strategies) · [Rating hints](#rating-hints-blind-comparison) · [Adding a strategy](#adding-a-prompting-strategy) · [Changing or adding models](#changing-or-adding-models) · [Tasks and databases](#tasks-and-databases) · [How answers are checked](#how-answers-are-checked) · [Tests](#tests) · [Data protection](#data-protection)

---

## How it works

```
 task ──► student writes SQL ──► checker (no LLM) ──► correct? ──► done
                                       │
                                       ▼ wrong
                       what went wrong: error message,
                       expected vs. returned rows, ...
                                       │
                                       ▼
              prompting strategy builds the prompt ──► LLM ──► hint
                                                                 │
                                                       leak check (does the
                                                       hint solve the task?)
```

Two design decisions run through the whole project:

1. **Checking is deterministic.** The student's query and the correct (gold) query both run on the practice database, and the results are compared. The LLM never decides whether an answer is correct.
2. **The LLM only writes hints.** It gets the task, the schema, the student's query and the checker's findings. *How* it is asked is defined by a **prompting strategy**, and comparing strategies (and models) is the core of the evaluation.

---

## Project structure

```
sitt-sql-tutor/
├── src/sitt/              BACKEND CODE (the importable package)
│   ├── paths.py               locations of config/, data/, output/
│   ├── database.py            practice databases: table structure, rows from Excel, sandboxed copies
│   ├── checker.py             compares a student's query with the gold query (no LLM)
│   ├── tasks.py               loads tasks and typical wrong answers from Excel
│   ├── llm.py                 talks to the LLM chosen in config/models.toml
│   ├── hints.py               builds a hint with a strategy and checks it for leaks
│   ├── diagnosis.py           finds the mistake with code (rules + clause comparison), used by "improved" strategies
│   ├── concepts.py            the SQL concepts that connect slides, tasks and mistakes (data/concepts.json)
│   ├── slides.py              what SITT knows about a student's slides: numbers + concept ids only (SlideMap)
│   ├── slide_picker.py        "My lecture slides" component for Streamlit pages
│   ├── sql_editor.py          query editor that marks the wrong parts (①, ②) of a checked query
│   ├── units.py               the 12 course topics (data/units.json) and which tasks belong to them
│   ├── progress.py            XP, streak, mastery, level and badges, computed from a list of events
│   ├── profile_store.py       keeps the progress profile in the student's browser
│   ├── ui/                    shared Streamlit screens: practice.py (task, editor, tutor), style.py, student.py
│   ├── components/            browser code: slide reading/matching, query editor, profile storage
│   ├── stepper.py             runs a query clause by clause for the "Step through your query" screen
│   ├── chat.py                Theory chat and "Ask about this task" (LLM answers as JSON, leak-checked)
│   └── strategies/            one file per prompting strategy
│       ├── common.py              shared pieces: tutor rules, case description
│       ├── zero_shot.py           baseline
│       ├── few_shot.py            with hand-written example hints
│       ├── chain_of_thought.py    diagnose first, then hint
│       ├── socratic.py            hint as guiding questions
│       ├── _improved.py           shared pieces of the "improved" group (stricter rules, hint checks)
│       └── diff_guided.py, self_check.py, ...   the "improved" strategies (see below)
├── app/                   STUDENT APP in the full design (Home, Practice, Theory, Game, Step-through)
│   ├── main.py                entry point: streamlit run app/main.py
│   ├── ui.py                  shared look (CSS, top bar, tables, mobile layout)
│   └── views/                 one file per screen; all data comes from src/sitt/
├── scripts/               PROGRAMS YOU RUN
│   ├── sitt_app.py            THE STUDENT APP: Home, Practice, Theory, Game (pages in sitt_pages/)
│   ├── app.py                 testing page for the team: any task with any model/strategy (Streamlit)
│   ├── tutor.py               interactive tutor in the terminal
│   ├── run_eval.py            evaluates strategies/models on the evaluation set
│   ├── rating.py              blind rating sheet across models + summary of the ratings
│   ├── slides_check.py        try the lecture-slide matching and check that slides stay local
│   └── mistake_audit.py       applies typical student mistakes to every task: does the diagnosis explain them?
├── config/
│   └── models.toml            list of LLMs that can be used
├── data/                  INPUT
│   ├── concepts.json                      SQL concepts: slide keywords, SQL patterns, concept cards
│   ├── units.json                         the 12 topics (units) as groups of concepts, with badge names
│   ├── badges.json                        badges besides the one per unit
│   ├── checks.json                        check-yourself questions for the Theory page
│   ├── basic_tasks.json                   starter tasks B1-B7 for units 1 and 2
│   ├── sql_practice_tasks.xlsx            practice tasks + SwissData database
│   └── sql_evaluation_set_combined.xlsx   exam-style tasks with wrong answers + Fund Awards database
├── output/                RESULTS of run_eval.py, one folder per model
│   ├── <model>/               e.g. gemini-flash/zero_shot_2026-11-24_1430.xlsx
│   └── rating/                rating sheets and summaries from rating.py
├── tests/                 automated tests (pytest)
├── .streamlit/config.toml colours of the browser UI
├── PROMPT_TESTING_GUIDE.md   how to write and test your own hint prompt
├── SLIDES_INTEGRATION_PLAN.md   plan for lecture slides + publishing on Streamlit (in progress)
├── COURSE_FEATURES_PLAN.md   plan for topics, exercise sheets, gamification and the real UI
├── pyproject.toml         package definition + test settings
├── requirements.txt       dependencies
└── .env.example           template for API keys (copy to .env)
```

Rule of thumb: code that other code imports goes in `src/sitt/`; anything you start yourself goes in `scripts/`. Scripts run directly from the repository root (`python scripts/...`).

---

## Setup

Requires Python 3.11 or newer.

```bash
git clone <repository-url>
cd sitt-sql-tutor

# Create a virtual environment (keeps this project's packages separate)
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -e ".[dev]"          # installs SITT and its dependencies (-e: code changes apply immediately)
# or, equivalently for running the scripts:  pip install -r requirements.txt

# API keys: copy the template and fill in the key(s) you have
copy .env.example .env          # Windows  (macOS/Linux: cp .env.example .env)
```

You only need a key for the model(s) you actually use. Free options are Google Gemini (key from [Google AI Studio](https://aistudio.google.com/)) and Groq ([console.groq.com](https://console.groq.com/)). Ollama runs locally without a key. Without any key you can still use everything with `--model offline`, which returns a placeholder instead of a real hint.

Check that everything works:

```bash
pytest
```

---

## The student app

```bash
streamlit run scripts/sitt_app.py
```

Four tabs, following our design PDF:

| Tab | What it shows |
|---|---|
| **Home** | "Continue where you stopped", the practice days of this week and the streak, and the learning path: 12 unit cards with status, slide range from the student's own slides, and progress |
| **Practice** | one task at a time, by unit ("Unit 4 · Task 3 of 8"), with the mastery line. The practice screen below, plus XP when a task is solved, "Solve now: +30 XP" and the three hint levels |
| **Theory** | where you are in the course, the topics, an explanation per concept, buttons to the student's slides, and a check-yourself question per unit (+10 XP). A chat over the slides comes later (it needs a local model, the slides are confidential) |
| **Game** | streak, XP, level, tasks solved, badges (earned and what's missing), how XP is earned, nickname. The leaderboard waits for the shared database |

**Progress** (XP, streak, badges) is computed from a list of events ("solved B1 without a hint on 2026-12-03") in `src/sitt/progress.py`. The events are kept in the student's own browser (`localStorage`), so they survive reloads; they are lost only in another browser, a private window, or when the browser data is cleared. Rules (XP values, mastery after 5 tasks without a hint, one freeze day per month) are constants at the top of `progress.py`.

Hints use `SITT_MODEL` / `SITT_STRATEGY` (default `ollama-llama` / `self_check_ladder`). For the deployed app, set `SITT_MODEL` to a cloud model: ollama only runs on your own laptop.

### The student app in the full design

```bash
streamlit run app/main.py
```

The same features as `scripts/sitt_app.py`, drawn in the layout of the design PDF, plus the screens that only exist here:

- **Practice:** task, query editor with marks, result and "How your query runs" in the middle, tutor with the three hint levels on the right; schema and sample rows below. "Ask about this task" chat in the tutor (answers are leak-checked, `sitt.chat`).
- **Step through your query:** runs the query clause by clause (FROM → WHERE → GROUP BY → HAVING → SELECT) and shows the rows after each step (`sitt.stepper`, no LLM).
- **Theory:** concept cards, check-yourself questions and slides as in `sitt_app.py`, plus a theory chat (`sitt.chat`, does not read the slides).
- Works on phones and tablets (the layout wraps; tables become cards on phones).

All data and rules come from `src/sitt/` (units, progress, hints, slides), so both apps show the same progress: it is the same profile in the browser (and in the shared database, see below).

**Testing mode** (sidebar, on by default): the testing page's controls in the design app. The sidebar then has the same **Compare models**, **model**, **prompting strategy** (including "custom (write your own)"), **Model settings** and **Testing tools** (reference solution, prompt of the last hint) as `scripts/app.py`, plus **Jump to task** (any task by id). Practice asks hints exactly as the testing page does: model, strategy and settings in each hint's label, leak warnings, the compared models side by side under the screen with **Ask again**, and no XP, hint cache or daily hint limit. The chats use the chosen model too. The controls are shared in `src/sitt/ui/testing.py`, so both pages always offer the same choices. Set `SITT_TESTING=off` to hide the switch, e.g. for the app the students use.

### Shared progress and the leaderboard (Supabase)

With two settings, progress is also saved in a shared database, so students see each other on the **weekly leaderboard** (Game page; their place on Home). Without them, progress stays only in the browser and the leaderboard shows only you, as before.

```
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SECRET_KEY=sb_secret_...
```

Put them in `.env` locally and in the app's **Secrets** on Streamlit Cloud. Use the **secret** key (Supabase → Project Settings → API Keys), never the publishable one: it stays on the server, browsers never see it.

- **One table**, created once in Supabase's SQL editor:
  ```sql
  create table public.profiles (
    id             uuid primary key,
    nickname       text not null default '',
    on_leaderboard boolean not null default false,
    events         jsonb not null default '[]',
    updated_at     timestamptz not null default now()
  );
  alter table public.profiles enable row level security;
  grant select, insert, update on public.profiles to service_role;
  ```
- **What is stored:** the browser's random id, the nickname, whether the student opted in, and the progress events (task solved, day, hints used). No names, no queries, nothing from slides.
- **Opt-in:** a student appears on the leaderboard only with a nickname and "Show me on the leaderboard" ticked (off by default). Others see only the nickname and the XP since Monday.
- **How it works** (`src/sitt/shared_store.py`, used by `src/sitt/profile_store.py`): when the browser sends its id, the stored profile is loaded and merged with the browser's, and every change is saved back. If the database can't be reached, the app keeps working with the browser's copy.
- **Not yet:** progress on another device (the phone and the laptop are two players), class codes, and XP checked on the server (a student who knows how could fake points: fine for a test, not for grading).

### A/B test of two hint prompts

In the student app, every **Get a hint** asks two prompts at once: `self_check_ladder` (the app's own strategy) and `s5_few_shot` (prompt S5, the best-scored prompt of the prompt testing). The student sees both hints as **Option A** and **Option B**, in random order so the side doesn't decide, clicks the one that helps more, and may write why. The next hint comes only after the vote. Each prompt continues its own hints (its 2nd hint builds on its own 1st one). If only one prompt gives a usable hint, it's shown as a normal hint without a vote. Testing mode never does this.

- **On by default.** `SITT_AB_TEST=off` turns it off (one hint from `SITT_STRATEGY`, as before). The two prompts are set in `src/sitt/ab_test.py` (`STRATEGIES`).
- **Votes** go to the table `hint_votes` of the shared database. Without it (or if saving fails), to `output/hint_votes.jsonl`. Create the table and a view that counts the votes once, in Supabase's SQL editor:
  ```sql
  create table public.hint_votes (
    id                bigint generated always as identity primary key,
    created_at        timestamptz not null default now(),
    profile_id        text not null,                 -- the browser's random id (as in profiles)
    nickname          text not null default '',
    task_id           text not null,
    hint_number       int  not null,                 -- 1st, 2nd or 3rd hint for this query
    student_sql       text not null default '',      -- the query the hints are about
    chosen_option     text not null check (chosen_option in ('A', 'B')),
    chosen_strategy   text not null,                 -- the prompt the student preferred
    reason            text not null default '',      -- why (optional)
    option_a_strategy text not null,
    option_a_hint     text not null,
    option_a_model    text not null default '',
    option_b_strategy text not null,
    option_b_hint     text not null,
    option_b_model    text not null default ''
  );
  alter table public.hint_votes enable row level security;
  grant select, insert on public.hint_votes to service_role;

  create view public.hint_vote_counts with (security_invoker = true) as
  select chosen_strategy                                       as prompt,
         count(*)                                              as votes,
         round(100.0 * count(*) / sum(count(*)) over (), 1)    as percent,
         count(*) filter (where reason <> '')                  as with_reason,
         count(distinct profile_id)                            as students
  from public.hint_votes
  group by chosen_strategy
  order by votes desc;
  grant select on public.hint_vote_counts to service_role;
  ```
- **Reading the results:** `hint_vote_counts` is the counter (votes and % per prompt). `hint_votes` has one row per vote with both hints, the query and the reason; download it as CSV from the Table Editor for the analysis. Unlike `profiles`, this table stores the student's query and the hints (needed to understand the votes), but no names and nothing from slides.

## Testing single tasks in the browser

```bash
streamlit run scripts/app.py
```

This opens a page in your browser (usually http://localhost:8501), based on the "Practice" screen of our design:

| Area | What it shows |
|---|---|
| **Sidebar** | choose the task (practice or exam-style), the **model** and the **prompting strategy** for hints |
| **Left** | the task, what's expected (number of rows and columns), and the **schema**: every table with its columns, keys underlined, foreign keys with →. "Show sample rows" previews any table |
| **Middle** | the query editor. **Run query** just runs it and shows the rows; **Check answer** compares with the expected result, listing unexpected rows first (missing rows are only counted, so the answer isn't given away) |
| **Right** | the tutor: hints for the last checked query (up to 3 per task, each building on the previous ones). A warning appears if the automatic leak check flags a hint |

**Testing tools** in the sidebar: show the reference solution, show the exact prompt and reply of the last hint, and reset a task. You can switch model or strategy between hints to compare them on the same mistake. Your query for each task is kept when you switch tasks.

Stop the app with `Ctrl+C` in the terminal.

## Using the tutor (terminal)

```bash
python scripts/tutor.py                                   # pick a task from the list
python scripts/tutor.py P5                                # start with task P5
python scripts/tutor.py E7 --strategy socratic --model groq-gpt-oss
```

Type a query and end it with `;`. If it's wrong, type `:hint` (up to 4 hints per task; each hint builds on the previous ones). Other commands: `:schema` (tables and columns), `:task`, `:next`, `:list`, `:quit`.

---

## Evaluating prompting strategies

The evaluation set contains 30 exam-style tasks, each with **3 typical wrong answers** and an expert explanation of why each is wrong. That makes **90 test cases**. `scripts/run_eval.py` sends every case to the LLM with a chosen strategy and saves all hints in an Excel file.

```bash
python scripts/run_eval.py --list                               # show available strategies and models
python scripts/run_eval.py                                      # all strategies, default model
python scripts/run_eval.py zero_shot few_shot                   # only these strategies
python scripts/run_eval.py few_shot --model groq-gpt-oss groq-qwen       # same strategy, two models
python scripts/run_eval.py zero_shot --tasks E1 E7 --limit 5    # quick test on a few cases
python scripts/run_eval.py zero_shot few_shot --subset screening --model groq-gpt-oss groq-qwen
                                                                # compare models on 10 representative tasks
python scripts/run_eval.py --model offline                      # test the pipeline without API calls
python scripts/run_eval.py --delay 4                            # wait 4 s between calls (free-tier rate limits)
```

**Strategy groups and CSV.** Strategies belong to a group: the four starter strategies are `baseline`; seven strategies built to make small models (e.g. llama3.1:8b) more accurate are `improved` (see `--list`). `--group improved` runs a whole group, and `--csv` additionally writes all hints of the run into **one CSV** per model plus a summary CSV per strategy (leaks, errors, tokens, LLM calls, seconds):

```bash
python scripts/run_eval.py --group improved --subset screening --model ollama-llama --csv
```

The `improved` strategies use [src/sitt/diagnosis.py](src/sitt/diagnosis.py), which finds the mistake **with code** before the LLM is called: rules for typical mistakes (aggregate in WHERE, integer division, LIMIT with ties, COUNT without DISTINCT, ...) plus a clause-by-clause comparison with the reference solution. Every results file has an "Automatic Diagnosis" column with its findings.

| Strategy | Idea |
|---|---|
| `diff_guided` | the LLM gets the code-based diagnosis instead of the full solution and only rewords it |
| `grounded` | like zero_shot, but the hint must first quote the wrong part of the student's query |
| `few_shot_misconceptions` | few-shot with examples of integer division, ties, per-row vs per-group, COUNT DISTINCT, wrong join column |
| `no_solution` | zero_shot without the reference solution (ablation: can't leak it, must find the mistake alone) |
| `two_step` | call 1 diagnoses (with solution), call 2 writes the hint **without** the solution |
| `self_check` | diff_guided + code checks on every hint (leak, contains the fix, invented aliases, too long); rejected hints are regenerated |
| `combined` | all of the above: code diagnosis → LLM diagnosis → grounded hint without solution → checked and retried |

Strategies that need several LLM calls define `generate(ctx, llm)` instead of only `build_messages()`; set `GROUP = "..."` in a strategy file to put it in a group.

**Subsets.** `--subset screening` runs 10 representative tasks (30 wrong queries) instead of all 90 cases, about a third of the tokens. It's meant for comparing models cheaply before the detailed strategy work. `--subset quick` is half of it: 5 of those tasks (15 wrong queries: join conditions, an SQL error with GROUP BY/HAVING, NOT EXISTS, ties with LIMIT, integer division), for an even faster model comparison. Subsets are defined in `TASK_SUBSETS` in [src/sitt/tasks.py](src/sitt/tasks.py); add your own there. Subset runs get the subset name in the file name (e.g. `zero_shot_screening_2026-11-24_1430.xlsx`), and every file's "Run Info" sheet lists which cases were included.

### Output

One folder per model, and inside it one Excel file per strategy. Files from the same run share the timestamp (`YYYY-MM-DD_HHMM`):

```
output/
├── gemini-flash/
│   ├── zero_shot_2026-11-24_1430.xlsx
│   ├── few_shot_2026-11-24_1430.xlsx
│   └── ...
└── groq-gpt-oss/
    ├── zero_shot_2026-11-24_1502.xlsx
    └── ...
```

The folder name is the model's name in `config/models.toml`. The exact provider model name is in each file's "Run Info" sheet.

**Sheet "Hints"**, one row per case:

| Column | Content |
|---|---|
| Task ID, Task, Topics, Difficulty | the exercise |
| Wrong Answer, Student Query | which wrong answer (A/B/C) and the query |
| Checker Status, Checker Feedback | what the automatic checker found |
| Why It Is Wrong (expert) | the expert explanation from the evaluation set (the gold standard to compare the hint with) |
| **Hint** | the hint the student would see |
| Leak Suspected, Leak Reason | automatic check: does the hint contain the solution or SQL that solves the task? |
| Rating: Hint Correct (1-5), Rating: Reveals Solution (Y/N), Rating: Notes | **empty yellow columns for manual rating** |
| Strategy, Model, Seconds, Prompt Tokens, Reply Tokens, Error | run details, incl. the real token usage reported by the provider |
| Full LLM Reply, Prompt Sent | the raw reply (e.g. incl. chain-of-thought analysis) and the exact prompt, for debugging |

**Sheet "Run Info"**: strategy, model settings, time, number of cases, number of suspected leaks and errors.

Suggested metrics for comparing strategies:
- **Leak rate:** share of hints that reveal the solution (automatic column + manual check).
- **Hint correctness:** does the hint point at the mistake described in "Why It Is Wrong"? (manual rating)
- **Helpfulness / tone:** notes.

---

## Rating hints (blind comparison)

Rating ten separate files is slow and makes it easy to favour a model you expect to be good. [scripts/rating.py](scripts/rating.py) puts all hints into **one sheet** and hides which model wrote them.

```bash
python scripts/rating.py create        # newest "screening" results of every model -> one rating sheet
# ... rate in Excel ...
python scripts/rating.py summarize     # reveals the models and compares them
```

**`create`** writes `output/rating/rating_screening_<date>_<time>.xlsx`:
- one block of rows per wrong query (same background colour), with one row per model's hint;
- models are labelled **A, B, C…** in a random order per block (blind rating); a hidden sheet "Key" records which is which;
- yellow columns to fill in: **Hint Correct (1–5)** and **Reveals Solution (Y/N)** (both with dropdown checks), and **Notes**. An empty Reveals cell counts as "N" once the hint has a score, so you only need to type Y;
- a "How to rate" sheet with the scale (5 = names exactly the expert's mistake … 1 = wrong or misleading).

**`summarize`** reads the (fully or partly) rated sheet and writes `…_summary.xlsx` next to it, without changing your ratings. It has one table per model (average correctness, share of good 4–5 and poor 1–2 hints, how often the solution was revealed, errors, speed, tokens) and one per model and strategy. The ranking is also printed in the terminal.

Options:
- `--subset all` rates full runs instead of screening runs; `--models` / `--strategies` limit what's included.
- **Adding a model later** without rating twice: `python scripts/rating.py create --keep-ratings output/rating/<old sheet>.xlsx` copies your existing ratings into the new sheet, so only the new hints are empty.

---

## Picking the model with an AI judge

We pick the model **before** designing the final prompting strategy, so all models are compared with the same simple strategy (`zero_shot`: one call per hint, no help from code). [scripts/judge.py](scripts/judge.py) ranks them by **response time, tokens and price**; an AI judge checks hint quality as a hurdle.

| Criterion | Scale | How |
|---|---|---|
| Correct | Pass/Fail | judge: is it factually correct (SQL, schema, query)? |
| No solution | Pass/Fail | judge: does it avoid giving away the solution? |
| Gold standard match | 0–2 | judge: how close is it to the expert explanation? |
| Misconception | 0–2 | judge: does it address the specific error in thinking? |
| Consistency | 0–2 | judge compares the hints of the repeated runs of the same case |
| Response time | seconds | measured during the runs, averaged over all runs |
| Tokens | per hint | prompt + reply tokens, averaged over all runs |
| Price | $ per hint | tokens × `price_input` / `price_output` in `config/models.toml` |

**Decision rule:** 1. exclude models with < 90% Pass on Correct or No solution (quality hurdle); 2. rank the rest by their **average position on response time, tokens per hint and price per hint** (each counts equally; 1 = fastest / fewest tokens / cheapest; equal values share a position, e.g. two free models are both 1st on price); 3. same average position: the higher quality score (mean of Gold standard and Misconception) wins.

```bash
# run 3 times, ideally at different times of day (Consistency, reliable times)
python scripts/run_eval.py zero_shot --subset quick --model groq-gpt-oss groq-gpt-oss-20b groq-qwen openai-mini claude-haiku --delay 4
python scripts/judge.py --subset quick --strategies zero_shot    # judge: claude-sonnet (default)
```

It writes `output/judge/judge_<subset>_<date>_<time>.xlsx` (and the Decision table as `.csv`) with the sheets **Decision** (per model: rank, average position, response time, tokens per hint, price per 1M tokens, price per 1000 hints, total tokens and price per run, the position on each factor and the judge's scores; winner in green, excluded models in grey), **Judgements** (every hint of the newest run with the judge's scores and reason), **Consistency** and **Criteria**, and prints the ranking. Verdicts are cached in `output/judge/cache.jsonl`, so a second run (e.g. after adding a model) only pays for new hints. The judge must be a model that doesn't train on our data and isn't one of the compared models (it may favour its own hints). Spot-check some judgements before trusting the hurdle. Once the final strategy exists, re-test the top 2 models with it.

---

## Adding a prompting strategy

Each strategy is one file in [src/sitt/strategies/](src/sitt/strategies/), and files there are found automatically. For a step-by-step walkthrough (two templates, trying a prompt in the app, comparing it with `self_check`), see [PROMPT_TESTING_GUIDE.md](PROMPT_TESTING_GUIDE.md).

1. Copy [zero_shot.py](src/sitt/strategies/zero_shot.py) to e.g. `role_play.py`.
2. Change `NAME`, `DESCRIPTION` and the prompt in `build_messages()`.
3. Done: `python scripts/run_eval.py role_play` runs it.

A strategy file contains:

```python
from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "role_play"                                   # name for the command line
DESCRIPTION = "Tutor persona of a friendly senior developer."
INCLUDE_SOLUTION = True                              # give the LLM the gold query? (better diagnosis, more leak risk)
SCHEMA = "relevant"                                  # how much schema to send (see "Saving tokens" below)

def build_messages(ctx: HintContext) -> list[dict]:
    """Return the chat messages for the LLM."""
    return [
        {"role": "system", "content": SYSTEM_RULES + "\nYou are a friendly senior developer ..."},
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)},
    ]

def extract_hint(reply: str) -> str:                 # optional
    """Turn the LLM's reply into the hint shown to the student."""
    return reply.strip()
```

What's available in `ctx` (a `HintContext`):
- `ctx.task`: the task (`.text`, `.gold_sql`, `.topic`, `.difficulty`, ...)
- `ctx.student_sql`: the student's query
- `ctx.check`: the checker result (`.status`, `.message`, `.expected_count`, `.got_count`, `.missing`, `.extra`)
- `ctx.schema`: the database schema as text
- `ctx.previous_hints`: hints already given

Helpers in [common.py](src/sitt/strategies/common.py): `SYSTEM_RULES` (the tutor's ground rules) and `describe_case(ctx, include_solution=..., schema=...)` (the attempt written out as text). You can use them, change them, or write your own prompt from scratch.

Ideas worth testing: with vs. without the reference solution (`INCLUDE_SOLUTION`), how much schema the LLM needs (`SCHEMA`), different personas, a stricter output format, more or different few-shot examples, hint levels (vague → specific).

---

## Changing or adding models

All models are listed in [config/models.toml](config/models.toml). Pick one with `--model <name>`, or change `default = ...` at the top of the file.

To add a model, copy an entry:

```toml
[models.gemini-pro]
base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
model = "gemini-2.5-pro"          # the provider's model name
api_key_env = "GEMINI_API_KEY"    # variable in .env that holds the key
temperature = 0.2                 # optional
max_tokens = 800                  # optional
reasoning_effort = "low"          # optional, reasoning models only (see below)
```

Every provider in the file (Gemini, Groq, OpenRouter, OpenAI, Anthropic, Ollama) accepts the OpenAI request format, so a new model needs no code changes. Model names change over time, so check the provider's documentation if a call fails with "model not found".

### Saving tokens (free-tier limits)

Free tiers limit how many tokens you can use per day (e.g. Groq: 200,000 per day for gpt-oss-120b). Three things keep usage low:

1. **Only the relevant schema.** By default (`SCHEMA = "relevant"` in each strategy file), a prompt contains only the tables used in the reference solution or the student's query, one compact line per table, keeping keys, foreign keys, allowed values and short notes. This roughly halves the schema part of the prompt. Options: `"full"` (all tables as CREATE TABLE statements), `"compact"` (all tables, one line each), `"relevant"`, `"none"`.
2. **Low reasoning effort.** Reasoning models (gpt-oss, Gemini 2.5, ...) "think" in hidden tokens that count against the quota. `reasoning_effort = "low"` in `config/models.toml` cuts these a lot and is enough for short hints.
3. **Measure it.** Every results file shows the real token usage per hint (Prompt Tokens / Reply Tokens columns) and in total ("Run Info" sheet), and the progress output shows tokens per call.

Prompt sizes with the defaults: about 550 tokens (zero_shot, socratic), 620 (chain_of_thought) and 1,000 (few_shot, because of its examples), plus the reply.

When a daily quota is used up, the error is reported right away instead of being retried.

### Where to find models

| Provider | Cost | Get a key | Model names |
|---|---|---|---|
| Google Gemini | free tier | [aistudio.google.com](https://aistudio.google.com/) | [ai.google.dev/gemini-api/docs/models](https://ai.google.dev/gemini-api/docs/models) |
| Groq | free tier | [console.groq.com](https://console.groq.com/) | [console.groq.com/docs/models](https://console.groq.com/docs/models) |
| OpenRouter | some free models | [openrouter.ai](https://openrouter.ai/) | [openrouter.ai/models](https://openrouter.ai/models) (filter by "free") |
| Ollama | free, local | no key needed | [ollama.com/library](https://ollama.com/library) |
| OpenAI | paid | [platform.openai.com](https://platform.openai.com/) | [platform.openai.com/docs/models](https://platform.openai.com/docs/models) |
| Anthropic (Claude) | paid | [console.anthropic.com](https://console.anthropic.com/) | [docs.anthropic.com](https://docs.anthropic.com/en/docs/about-claude/models) |

### Recommended workflow for comparing models

1. **Test the pipeline first** with `--model offline` (no costs).
2. **Pick the best strategy on one cheap model.** Run all strategies on one free model, e.g. `python scripts/run_eval.py --model groq-gpt-oss`, and rate the hints.
3. **Compare models on a fixed setup.** Keep the strategy (and the temperature) the same and change only the model, so differences come from the model:
   `python scripts/run_eval.py few_shot --model groq-gpt-oss groq-gpt-oss-20b groq-qwen`
4. **Start small.** Use `--limit 10` until a model works, then run all 90 cases. On free tiers, add `--delay 4` if you hit rate limits.
5. **Compare** the "Run Info" sheets (leak counts) and the manual ratings across `output/<model>/` folders.

Good model types to compare: a small and a large model from the same family (does size matter?), an open model (Llama / gpt-oss) vs. a commercial one (Gemini / GPT / Claude), and a local model (Ollama) as the privacy-friendly option.

---

## Tasks and databases

All tasks and data come from the two Excel workbooks in [data/](data/):

| Workbook | Tasks | Database | Tables |
|---|---|---|---|
| `sql_practice_tasks.xlsx` | P1–P15 (sheet "Tasks") | SwissData Solutions AG, an IT & consulting company | employees, customers, products, suppliers, orders, order_items, invoices |
| `sql_evaluation_set_combined.xlsx` | E1–E30 (sheet "Evaluation Set"), each with 3 wrong answers | Fund Manager Awards | Bank, Manager, Ceremony, Category, Ranking |

- **Editing data or tasks:** change the Excel file. Each table is a sheet, and the first row holds the column names. New task rows are picked up automatically, because columns are found by their header ("Task", "Solution", "Wrong Answer A", "Why A is wrong", ...).
- **Table structure** (columns, keys, constraints) is defined in [src/sitt/database.py](src/sitt/database.py). If you add a column in Excel, add it there too. SITT reports a clear error if a sheet and the definition don't match.
- **Sorting:** row order is only checked where the task asks for it. This is set in `TASK_OVERRIDES` in [src/sitt/tasks.py](src/sitt/tasks.py).
- **Concepts:** every task is tagged with SQL concepts from [data/concepts.json](data/concepts.json) (e.g. `GROUP_BY, HAVING`). Tags are detected from the gold query automatically; to set them by hand, add a column "Concepts" to the task sheet. The column always wins, and unknown ids are reported when the tasks are loaded.
- The "Quiz Format" sheet is not used yet.

---

## Lecture slides (in progress)

Students can open their own lecture slides (PDF) so that tasks and hints can point to the right slide. The slides are read **in the student's browser** and never uploaded: Python only receives lecture and slide numbers plus concept ids, and [src/sitt/slides.py](src/sitt/slides.py) rejects anything else. The full plan is in [SLIDES_INTEGRATION_PLAN.md](SLIDES_INTEGRATION_PLAN.md).

```bash
streamlit run scripts/slides_check.py
```

Click **Upload slides** in the sidebar and choose your PDFs (one per lecture), a ZIP of them, or use **Upload a folder**. Click a slide button to open the slide large (← → to browse, Esc to close). The page shows where each concept is introduced, which tasks fit each lecture, and everything the server received. It also explains how to confirm in the browser's network tab that no slide content is uploaded.

- **Never use `st.file_uploader` for slides:** it sends the file to the server. A test checks for this.
- The matching rules (keywords and title words per concept) are in [data/concepts.json](data/concepts.json); the browser code is in [src/sitt/components/](src/sitt/components/).

---

## How answers are checked

[src/sitt/checker.py](src/sitt/checker.py) runs both queries on fresh in-memory copies of the database and compares the results:

- Rows are compared as a multiset: duplicates count, and order doesn't matter unless the task asks for sorting (ties may come in any order).
- Column names and column order don't matter.
- Numbers are compared after rounding to 6 decimal places.
- For UPDATE/INSERT tasks (E29, E30), the contents of all tables after the statement are compared.
- Students can only read data. Write statements are only allowed in tasks that ask for them, and then only on a throw-away copy. Queries that run too long (e.g. a forgotten join condition) are stopped.

The result says *what* is wrong, for example "expected 7 rows, got 6", plus example rows that are missing or extra. The student sees it, and so does the LLM, which helps it target the real mistake.

---

## Tests

```bash
pytest
```

The tests check that:
- every gold solution is accepted and returns the row count stated in the workbook;
- all 90 wrong answers are rejected;
- the checker's rules work as described above;
- strategies build valid prompts, and the leak check works;
- the code diagnosis finds a relevant mistake for every wrong answer, and the hint checks reject bad hints;
- the evaluation runner writes one Excel file per strategy (and the CSV files with `--csv`);
- the rating sheet is built blind and summarised correctly.

No API key is needed: the tests use the offline model.

---

## Data protection

Some free tiers (e.g. Gemini's free tier) may use prompts for training. That is fine while we only send **our own** tasks and data (as now). As soon as **UZH course material or real test participants' queries** are involved, use a provider that does not train on API data: a paid API, seminar credits, or a local model via Ollama. Keep API keys in `.env` only, which git ignores.

Status of the models in `config/models.toml`: **`ollama-llama`** runs locally (nothing leaves your computer) and is the model we currently use. Gemini's free tier trains on prompts, so it is **not** suitable for confidential data. Groq states that it does not train on API data; turn on Zero Data Retention in its console before sending anything confidential.

**This is enforced in the code:** every model in `config/models.toml` has `no_training = true` or `false`. A model with `false` (Gemini free tier, OpenRouter) is blocked with an error message wherever it is used (testing page, student app, tutor, evaluation). Allowed: `groq-*`, `openai-mini`, `claude-haiku`, `ollama-llama`, `offline`. For a test without student data you can unblock them with `SITT_ALLOW_TRAINING=1` in `.env`; never set it in the deployed app.

---

## Design principles

- **Hints, not solutions.** The tutor guides students towards the answer and never writes the full correct query.
- **Practice over speed.** Rewards favour regular, independent practice (planned gamification).
- **Transparent evaluation.** Prompt variants and hint quality are tested against a gold standard before they reach students.

## Team

- Ilaria Nissotti Revel
- Linus Frick
- Louise Wille
- Anja Fischer

## Acknowledgements

Developed in the course *Prompt Engineering: Innovation through Generative AI* at the University of Zurich, under the supervision of Prof. Dr. Thiemo Wambsganss.
