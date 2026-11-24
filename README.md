# SITT: SQL Intelligent Tutoring Tool

SITT is an AI-powered tutor that helps students learn SQL. A student gets a task, writes a query, and SITT checks it. If the query is wrong, an LLM writes a **hint, not the solution**, so the student can find the mistake on their own.

> **Status:** Work in progress. Group project for the UZH course *Prompt Engineering: Innovation through Generative AI* (Prof. Dr. Thiemo Wambsganss, autumn 2026).

**Contents:** [How it works](#how-it-works) · [Project structure](#project-structure) · [Setup](#setup) · [Testing single tasks in the browser](#testing-single-tasks-in-the-browser) · [Using the tutor (terminal)](#using-the-tutor-terminal) · [Evaluating prompting strategies](#evaluating-prompting-strategies) · [Adding a strategy](#adding-a-prompting-strategy) · [Changing or adding models](#changing-or-adding-models) · [Tasks and databases](#tasks-and-databases) · [How answers are checked](#how-answers-are-checked) · [Tests](#tests) · [Data protection](#data-protection)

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
│   └── strategies/            one file per prompting strategy
│       ├── common.py              shared pieces: tutor rules, case description
│       ├── zero_shot.py           baseline
│       ├── few_shot.py            with hand-written example hints
│       ├── chain_of_thought.py    diagnose first, then hint
│       └── socratic.py            hint as guiding questions
├── scripts/               PROGRAMS YOU RUN
│   ├── app.py                 browser UI for testing single tasks (Streamlit)
│   ├── tutor.py               interactive tutor in the terminal
│   └── run_eval.py            evaluates strategies/models on the evaluation set
├── config/
│   └── models.toml            list of LLMs that can be used
├── data/                  INPUT
│   ├── sql_practice_tasks.xlsx            practice tasks + SwissData database
│   └── sql_evaluation_set_combined.xlsx   exam-style tasks with wrong answers + Fund Awards database
├── output/                RESULTS of run_eval.py, one folder per model
│   └── <model>/               e.g. gemini-flash/zero_shot_2026-11-24_1430.xlsx
├── tests/                 automated tests (pytest)
├── .streamlit/config.toml colours of the browser UI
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

**Subsets.** `--subset screening` runs 10 representative tasks (30 wrong queries) instead of all 90 cases, about a third of the tokens. It's meant for comparing models cheaply before the detailed strategy work. Subsets are defined in `TASK_SUBSETS` in [src/sitt/tasks.py](src/sitt/tasks.py); add your own there. Subset runs get the subset name in the file name (e.g. `zero_shot_screening_2026-11-24_1430.xlsx`), and every file's "Run Info" sheet lists which cases were included.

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

## Adding a prompting strategy

Each strategy is one file in [src/sitt/strategies/](src/sitt/strategies/), and files there are found automatically.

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
- The "Quiz Format" sheet is not used yet.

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
- the evaluation runner writes one Excel file per strategy.

No API key is needed: the tests use the offline model.

---

## Data protection

Some free tiers (e.g. Gemini's free tier) may use prompts for training. That is fine while we only send **our own** tasks and data (as now). As soon as **UZH course material or real test participants' queries** are involved, use a provider that does not train on API data: a paid API, seminar credits, or a local model via Ollama. Keep API keys in `.env` only, which git ignores.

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
