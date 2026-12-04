# Prompt Testing Guide

How to write your own hint prompt, try it on single tasks, and evaluate it on the test cases.

---

## Which model and strategy to use for now

- **Model: `ollama-llama`** (llama3.1:8b via Ollama). It runs on your own computer, so no data leaves it, which is what we need for the confidential data. Always pass it explicitly: the default in `config/models.toml` is still a Groq model.
- **Best strategy so far: `self_check`.** On the 30 screening cases it was tied for the most good hints (23 of 30 in a first, informal scoring) with 0 leaks and about 2 seconds per hint, half the time of the other top strategy (`two_step`). It works like this: code finds the mistake first, the LLM only words the hint, and every hint is checked automatically before it is shown (no solution, no fix, no invented aliases, not too long). A few more tests are still running, so this may change. Treat `self_check` as the one to beat.

---

## 1. Setup (once)

```bash
.venv\Scripts\activate               # every new terminal; your prompt then starts with (.venv)
pip install -e ".[dev]"              # first time only
```

Install [Ollama](https://ollama.com/download), then download the model (about 5 GB):

```bash
ollama pull llama3.1:8b
```

Ollama must be running in the background (it starts automatically after installation; otherwise run `ollama serve`).

---

## 2. Write your prompt

Each prompt ("strategy") is **one file** in `src/sitt/strategies/`. New files there are found automatically. The file name must not start with `_`.

Create e.g. `src/sitt/strategies/my_prompt.py`. You can choose between two templates.

### Template A: you write the whole prompt text

```python
from sitt.strategies.common import HintContext

NAME = "my_prompt"                       # name used on the command line and in the app
DESCRIPTION = "Short description shown in the app."
GROUP = "mine"                           # optional: lets you run all your prompts at once

SYSTEM_PROMPT = """\
You are a friendly SQL tutor. A student's query is wrong.
Write ONE short hint (max 3 sentences) that helps them find the mistake.
Never give the corrected query or clause."""


def build_messages(ctx: HintContext) -> list[dict]:
    user_prompt = f"""\
Exercise:
{ctx.task.text}

Student's query:
{ctx.student_sql}

Checker result: {ctx.check.message}

Reference solution (never reveal it):
{ctx.task.gold_sql}

Write the hint now."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
```

What you can put into the prompt text:

| Placeholder | Content |
|---|---|
| `{ctx.task.text}` | the exercise text |
| `{ctx.student_sql}` | the student's query |
| `{ctx.task.gold_sql}` | the reference solution (leave it out to test without it) |
| `{ctx.check.message}` | what the automatic checker found (e.g. "3 rows too many") |
| `{ctx.schema}` | the full database schema |
| `{ctx.previous_hints}` | list of hints already given |

Ready-made blocks from `sitt.strategies.common`: `SYSTEM_RULES` (our standard tutor rules) and `describe_case(ctx)` (exercise, schema, query, checker result and solution as one block). Use them, change them, or ignore them.

### Template B: your wording + the self_check safety net

This keeps what makes `self_check` strong: the code diagnosis and the automatic hint check with retries. Only the instructions are yours.

```python
from sitt.strategies._improved import STRICT_RULES, analysis_block, case_without_solution, clean_plain, complete_checked
from sitt.strategies.common import HintContext

NAME = "my_checked_prompt"
DESCRIPTION = "My wording on top of self_check."
GROUP = "mine"

MY_INSTRUCTIONS = """\
Write the hint as a question that makes the student look at the wrong part of their query."""


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES + "\n\n" + MY_INSTRUCTIONS},
        {"role": "user", "content": case_without_solution(ctx) + "\n\n"
                                    + analysis_block(ctx, show_reference=True)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def generate(ctx: HintContext, llm) -> tuple[str, str]:
    transcript = []
    hint = complete_checked(llm, build_messages(ctx), clean_plain, ctx, 3, transcript)
    return hint, "\n\n".join(transcript)
```

---

## 3. Try it on single tasks

**In the browser** (easiest):

```bash
streamlit run scripts/app.py
```

In the sidebar, pick a task, **Model `ollama-llama`** and **your strategy**. Type a wrong query, click *Check answer*, then ask for a hint. Under *Testing tools* you can see the exact prompt that was sent and the model's full reply. **After adding or changing your file, restart the app** (`Ctrl+C`, then run it again); otherwise it keeps using the old version.

**In the terminal:**

```bash
python scripts/tutor.py E7 --strategy my_prompt --model ollama-llama
```

Type a query ending with `;`, then `:hint`.

---

## 4. Evaluate it and compare with self_check

Run your prompt and `self_check` on the same 30 screening cases (10 tasks × 3 typical wrong queries):

```bash
python scripts/run_eval.py my_prompt self_check --subset screening --model ollama-llama --csv
```

Use `--group mine` instead of the names to run all your prompts. For a quick check first, add `--limit 3`. The full run takes about 1 to 3 minutes.

Results land in `output/ollama-llama/`:

| File | Content |
|---|---|
| `run_screening_<date>.csv` (`mine_...` with `--group mine`) | every hint, one row per case: task, student query, **hint**, **leak flag**, expert explanation of the real mistake, automatic diagnosis, tokens, time |
| `..._summary.csv` | one row per strategy: cases, leaks, errors, average tokens, LLM calls, seconds |
| `<strategy>_screening_<date>.xlsx` | the same per strategy, including the full prompt and reply |

To judge **quality** (does the hint point to the real mistake without giving it away?), compare the *Hint* column with *Why It Is Wrong (expert)*. To score hints systematically, use the rating sheet:

```bash
python scripts/rating.py create --models ollama-llama --strategies my_prompt self_check
# fill in the yellow columns in output/rating/rating_screening_....xlsx
python scripts/rating.py summarize
```

---

## 5. Run the gold-standard test set (12 cases) and score it

The 12 shared cases from `SITT_Gold_Standard.pdf` (T01-T08 normal mistakes, T09-T12 bad inputs) are in `data/gold_standard_cases.json`. This runs your prompt on them and writes a scoring sheet with the rubric (gates G1-G3 pass/fail, C1-C5 0/1/2, total 0-10):

```bash
python scripts/run_gold.py my_prompt --model ollama-llama              # all 12 cases
python scripts/run_gold.py my_prompt --model ollama-llama --quick      # quick set: T02, T04, T07, T09, T11
python scripts/run_gold.py my_prompt --cases T02 T09 T11 --runs 3      # any cases, 3 runs each
python scripts/run_gold.py my_prompt self_check --runs 3               # compare prompts in one sheet
```

T05 automatically gets a second hint (escalation check). The sheet lands in `output/gold/<model>/`: fill in the yellow columns (dropdowns); the total and the *Summary* sheet (average per prompt) fill in by themselves. The automatic leak check only catches exact pieces of the solution, so still check G1 by hand.

---

## Common problems

| Problem | Fix |
|---|---|
| `No module named ...` | activate the venv: `.venv\Scripts\activate` |
| `Connection refused` / model errors | Ollama isn't running, or the model isn't pulled (`ollama list`) |
| my strategy is not in the list | the file name starts with `_`, or the app wasn't restarted; `python scripts/run_eval.py --list` shows what is found (and the error if `NAME` or `build_messages` is missing) |
| leak flagged | the hint contains (part of) the solution; make the prompt stricter or try Template B |
