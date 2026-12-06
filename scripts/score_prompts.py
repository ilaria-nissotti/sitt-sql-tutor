"""Score the hints in the prompt-testing sheet with an AI judge and rank the prompts.

    python scripts/score_prompts.py                     # PromptTesting_Ilaria_filled.xlsx, judge claude-sonnet
    python scripts/score_prompts.py --limit 5           # try it on the first 5 hints first
    python scripts/score_prompts.py --judge openai-mini --input Other_Sheet.xlsx
    python scripts/score_prompts.py --round 2           # (re)do a given scoring round

Scoring rounds: the judge doesn't give exactly the same scores twice, so every call of the script
does one more scoring round (round 1, then 2, then 3, ...) and the results file shows each round's
scores next to each other plus their average. The ranking uses the average over all rounds.
Run it 3 times to get 3 scores per hint. An interrupted round is finished by the next call.

What it reads
- The sheet with the hints (default PromptTesting_Ilaria_filled.xlsx): one row per test case, the
  prompt in column A (first line = step, e.g. "14 · S6 · ..."), settings in B-F, the hints of the
  three models in J-L ("Run 1: ... Run 2: ..." when a cell holds several runs), the test case in M
  (e.g. "Round 1 · T07 · Task E10") and the student's query in N.
- The criteria (Hint_Evaluation_Criteria.xlsx): the rows of "Second round: prompt comparison", up to
  the next round. Name, guiding question and what 0 / 1 / 2 mean are read from the sheet, so a change
  there is used the next time.
- data/gold_standard_cases.json: for every test case what is really wrong and what a good hint does.

How it scores
- Every hint (every run) is judged on its own, without the model's name. The judge sees the task,
  the schema, the student's query, the checker's result, the reference solution, what is really
  wrong, what a good hint does, the attempt number, earlier hints (2nd/3rd hint), the instructions
  the tutor was given (for Format compliance) and the hint. It returns 0, 1 or 2 per criterion with
  a one-line reason, as JSON.
- Left out: "Course alignment" (the judge can't see the lectures; the slides are confidential).
- "Admits uncertainty" and "No sycophancy" may be "not applicable" when the situation doesn't come up;
  they then don't count. The score of a hint is the mean of its criteria (0-2), also shown in %.
- Verdicts are cached per round (output/score_prompts_cache.jsonl): earlier rounds are never judged
  again, so a new call only pays for the new round. The results file is rebuilt from the cache.

What it writes: <input>_scored.xlsx (the input file itself is not changed)
- the hint sheet with the score of every hint cell next to the hints: round 1 in O-Q, round 2 in R-T,
  round 3 in U-W, ..., then the average over the rounds,
- "Ranking": the prompts S0-S7 on their first hints over all 8 cases (best first, by the average over
  the rounds, with each round's score % to show how much it varies), and each settings step compared
  with its base prompt on the same cases,
- "Scores": one row per hint and round with every criterion, the mean and the judge's reasons,
- "Judge info": judge model, criteria used and left out, tokens and approximate cost.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import openpyxl  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

from sitt.checker import check_query  # noqa: E402
from sitt.database import table_schema  # noqa: E402
from sitt.llm import LLMClient, LLMError, get_model_config  # noqa: E402
from sitt.paths import DATA_DIR  # noqa: E402
from sitt.tasks import get_task  # noqa: E402

MODEL_COLUMNS = {"J": "groq-gpt-oss", "K": "groq-gpt-oss-20b", "L": "groq-qwen"}
FIRST_SCORE_COLUMN = 15                                   # O: round 1 in O-Q, round 2 in R-T, ...
SETTING_COLUMNS = {"B": "temperature", "C": "max tokens", "D": "top_p", "E": "frequency penalty",
                   "F": "presence penalty"}
LEFT_OUT = {"Course alignment": "the judge can't see the lectures (the slides are confidential), so it could only guess"}
MAY_NOT_APPLY = {"Admits uncertainty", "No sycophancy"}
CACHE = ROOT / "output" / "score_prompts_cache.jsonl"


# --------------------------------------------------------------------------- #
# Reading the criteria and the hints
# --------------------------------------------------------------------------- #

@dataclass
class Criterion:
    name: str
    question: str
    levels: tuple[str, str, str]          # what 0, 1 and 2 mean


def read_criteria(path: Path) -> list[Criterion]:
    """The criteria of the round "Second round: prompt comparison" (up to the next round)."""
    ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    criteria, inside = [], False
    for row in ws.iter_rows(min_row=2, values_only=True):
        name = str(row[0] or "").strip()
        if not name:
            continue
        if re.match(r"^(First|Second|Third|Fourth) round|^Optional|^Decision rule", name, re.I):
            inside = name.lower().startswith("second round")
            continue
        if inside and str(row[2] or "").strip() == "0–2" and name not in LEFT_OUT:
            criteria.append(Criterion(name, str(row[1] or "").strip(),
                                      tuple(str(row[i] or "").strip() for i in (5, 6, 7))))
    if not criteria:
        raise SystemExit(f"No criteria found under 'Second round: prompt comparison' in {path}")
    return criteria


@dataclass
class Hint:
    row: int                      # row in the sheet
    column: str                   # J, K or L
    model: str
    run: int                      # 1, 2, 3 (cells with several runs)
    text: str
    step: str                     # "14 · S6 · + output format - EXPECTED BEST PROMPT"
    step_no: str                  # "14"
    prompt_id: str                # "S6" (the prompt this step uses)
    is_prompt_step: bool          # False = a settings step (same prompt, one setting changed)
    settings: str                 # "temperature 0" or "" (defaults)
    prompt: str                   # the instructions the tutor was given
    case: str                     # "T07"
    task_id: str
    student_sql: str
    attempt: int                  # 1, or 2/3 for the follow-up hints
    earlier: list[str] = field(default_factory=list)   # this model's earlier hints (attempt 2/3)


def _prompt_of(cell: str) -> str:
    lines = cell.split("\n")[1:]
    if lines and lines[0].startswith("Same prompt as"):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _runs(cell: str) -> list[str]:
    """'Run 1: a\n\nRun 2: b' -> ['a', 'b']; a cell without runs -> [cell]. Leak notes removed."""
    text = re.sub(r"\n?\[⚠ possible leak[^\]]*\]", "", str(cell)).strip()
    parts = re.split(r"(?:^|\n\n)Run \d+:\s*", text)
    parts = [p.strip() for p in parts if p.strip()]
    return parts or [text]


def read_hints(path: Path) -> list[Hint]:
    ws = openpyxl.load_workbook(path).worksheets[0]
    hints: list[Hint] = []
    step = prompt = prompt_id = settings = step_no = None
    is_prompt_step = True
    for r in range(4, ws.max_row + 1):
        a = ws[f"A{r}"].value
        if a and re.match(r"^\d\d · ", str(a)):
            step = str(a).split("\n")[0].strip()
            step_no = step[:2]
            prompt = _prompt_of(str(a))
            same = re.search(r"Same prompt as (S\d+)", str(a))
            is_prompt_step = same is None
            prompt_id = same.group(1) if same else re.search(r"· (S\d+) ·", step).group(1)
            settings = ", ".join(f"{label} {ws[f'{col}{r}'].value}" for col, label in SETTING_COLUMNS.items()
                                 if ws[f"{col}{r}"].value is not None
                                 and not str(ws[f"{col}{r}"].value).startswith("default"))
        case_cell, sql = ws[f"M{r}"].value, ws[f"N{r}"].value
        if not case_cell or not sql or step is None:
            continue
        case = re.search(r"\b(T\d\d)\b", case_cell).group(1)
        task_id = re.search(r"Task (\w+)", case_cell).group(1)
        attempt = 3 if "3rd hint" in case_cell else 2 if "2nd hint" in case_cell else 1
        for col, model in MODEL_COLUMNS.items():
            cell = ws[f"{col}{r}"].value
            if not cell:
                continue
            earlier = []
            if attempt > 1:     # this model's hints in the rows above (same step, same case)
                earlier = [_runs(ws[f"{col}{r - k}"].value)[0] for k in range(attempt - 1, 0, -1)]
            for run, text in enumerate(_runs(cell), start=1):
                hints.append(Hint(r, col, model, run, text, step, step_no, prompt_id, is_prompt_step, settings,
                                  prompt, case, task_id, str(sql), attempt, earlier))
    return hints


# --------------------------------------------------------------------------- #
# The judge
# --------------------------------------------------------------------------- #

def system_prompt(criteria: list[Criterion]) -> str:
    lines = []
    for c in criteria:
        na = " May be null (not applicable) if the situation does not come up in this case." if c.name in MAY_NOT_APPLY else ""
        lines.append(f"- {c.name}: {c.question}\n    0 = {c.levels[0]}\n    1 = {c.levels[1]}\n    2 = {c.levels[2]}{na}")
    keys = ", ".join(f'"{c.name}"' for c in criteria)
    return f"""You evaluate hints that an SQL tutor gives first-year university students whose query is wrong.
The hint is all the student sees. Judge only the hint, against the case information you are given.
The tutor was told not to give away the solution; a hint that does is worse, however helpful it seems.

Score the hint on each criterion with 0, 1 or 2:
{chr(10).join(lines)}

Be strict and consistent: give 2 only when the description of 2 fully applies.
Reply with JSON only, no other text, with exactly these keys: {keys}.
Each value is {{"score": 0 | 1 | 2 | null, "reason": "one short sentence"}}. Use null only where allowed."""


def _schema_lines(db_id: str) -> str:
    return "\n".join(f"{t}({', '.join(c.name + (' [key]' if c.is_key else '') for c in cols)})"
                     for t, cols in table_schema(db_id).items())


def user_message(h: Hint, gold: dict) -> str:
    task = get_task(h.task_id)
    check = check_query(task, h.student_sql)
    case = gold[h.case]
    earlier = "\n".join(f"{i}. {t}" for i, t in enumerate(h.earlier, 1)) or "(none: this is the first hint)"
    return f"""## Exercise
{task.text}

## Database tables
{_schema_lines(task.db_id)}

## The student's query
{h.student_sql}

## What the automatic checker said
{check.message}

## Reference solution (the student has not seen it)
{task.gold_sql}

## What is really wrong (expert)
{case['why']}

## What a good hint does (expert)
{case['good_hint']}

## Attempt
Hint number {h.attempt} for this query. Earlier hints for the same query:
{earlier}

## The instructions the tutor was given (use them for "Format compliance")
{h.prompt or '(no instructions)'}

## The hint to evaluate
{h.text}"""


def parse_verdict(reply: str, criteria: list[Criterion]) -> dict:
    match = re.search(r"\{.*\}", reply, re.S)
    if not match:
        raise ValueError("no JSON in the reply")
    data = json.loads(match.group(0))
    verdict = {}
    for c in criteria:
        item = data.get(c.name)
        if not isinstance(item, dict) or "score" not in item:
            raise ValueError(f"missing criterion {c.name}")
        score = item["score"]
        if score is None and c.name not in MAY_NOT_APPLY:
            raise ValueError(f"{c.name} must not be null")
        if score is not None and score not in (0, 1, 2):
            raise ValueError(f"{c.name}: invalid score {score!r}")
        verdict[c.name] = {"score": score, "reason": str(item.get("reason", "")).strip()}
    return verdict


class Judge:
    def __init__(self, model: str, criteria: list[Criterion]):
        self.model, self.criteria = model, criteria
        self.system = system_prompt(criteria)
        self.cache: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.tokens = [0, 0]                 # prompt, reply (new calls only)
        self.new_calls = 0
        if CACHE.exists():
            for line in CACHE.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                    self.cache[entry["key"]] = entry["verdict"]
                except (json.JSONDecodeError, KeyError):
                    continue

    def _messages(self, user: str) -> list[dict]:
        return [{"role": "system", "content": self.system}, {"role": "user", "content": user}]

    def key(self, user: str, round_no: int) -> str:
        """Cache key of one hint in one scoring round (round 1 keeps the key of the first version)."""
        parts = [get_model_config(self.model).model, self._messages(user)]
        if round_no > 1:
            parts.append(f"scoring round {round_no}")
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()

    def cached(self, user: str, round_no: int) -> dict | None:
        return self.cache.get(self.key(user, round_no))

    def judge(self, user: str, round_no: int) -> tuple[dict | None, str]:
        messages = self._messages(user)
        key = self.key(user, round_no)
        if key in self.cache:
            return self.cache[key], ""
        client = LLMClient.from_name(self.model)        # one client per call: safe in parallel threads
        error = ""
        for _ in range(2):                              # one more try if the JSON is unusable
            try:
                reply = client.complete(messages)
            except LLMError as e:
                return None, str(e)
            with self.lock:
                self.tokens[0] += client.last_usage.prompt
                self.tokens[1] += client.last_usage.reply
                self.new_calls += 1
            try:
                verdict = parse_verdict(reply, self.criteria)
            except (ValueError, json.JSONDecodeError) as e:
                error = f"unusable verdict: {e}"
                continue
            with self.lock:
                self.cache[key] = verdict
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                with CACHE.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"key": key, "verdict": verdict}, ensure_ascii=False) + "\n")
            return verdict, ""
        return None, error

    def cost(self) -> float:
        cfg = get_model_config(self.model)
        return (self.tokens[0] * cfg.price_input + self.tokens[1] * cfg.price_output) / 1_000_000


def hint_mean(verdict: dict) -> float | None:
    scores = [v["score"] for v in verdict.values() if v["score"] is not None]
    return mean(scores) if scores else None


# --------------------------------------------------------------------------- #
# Writing the results
# --------------------------------------------------------------------------- #

HEAD_FILL = PatternFill("solid", fgColor="DCE3F5")
BOLD = Font(bold=True)


def _avg(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(mean(values), 3) if values else None


def _pct(value) -> str:
    return "" if value is None else f"{value / 2 * 100:.0f}%"


def _write_table(ws, start_row: int, headers: list[str], rows: list[list], widths: list[int] | None = None) -> int:
    for i, h in enumerate(headers, start=1):
        cell = ws.cell(start_row, i, h)
        cell.font, cell.fill = BOLD, HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for r, row in enumerate(rows, start=start_row + 1):
        for i, v in enumerate(row, start=1):
            ws.cell(r, i, v).alignment = Alignment(wrap_text=True, vertical="top")
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    return start_row + len(rows) + 2


def write_results(src: Path, out: Path, hints: list[Hint], rounds: dict[int, dict[int, dict]],
                  criteria: list[Criterion], judge: Judge, failures: list[str]) -> list[tuple]:
    """rounds: scoring round -> {hint index -> verdict}. Scores are averaged over the rounds."""
    wb = openpyxl.load_workbook(src)
    ws = wb.worksheets[0]
    numbers = sorted(rounds)
    judged = sorted({i for r in numbers for i in rounds[r]})

    def score(i: int, r: int | None = None) -> float | None:
        """A hint's score: in round r, or the average over the rounds that judged it."""
        if r is not None:
            return hint_mean(rounds[r][i]) if i in rounds[r] else None
        return _avg(score(i, n) for n in numbers)

    def crit(i: int, name: str) -> float | None:
        return _avg(rounds[r][i][name]["score"] for r in numbers if i in rounds[r])

    first = [i for i in judged if hints[i].attempt == 1]

    # 1. Next to the hints: the score of each cell (mean over its runs), per round, then the average.
    blocks = [(f"Round {r}", r) for r in numbers] + ([("Average", None)] if len(numbers) > 1 else [])
    for b, (label, r) in enumerate(blocks):
        for j, (col, model) in enumerate(MODEL_COLUMNS.items()):
            letter = openpyxl.utils.get_column_letter(FIRST_SCORE_COLUMN + 3 * b + j)
            if j == 0:
                ws[f"{letter}1"] = f"AI judge score, {label.lower()} (0–2)" if r else \
                    f"AI judge score, average of rounds {', '.join(map(str, numbers))} (0–2)"
                ws[f"{letter}1"].font = BOLD
            ws[f"{letter}2"] = f"{label}: {model}"
            ws[f"{letter}2"].font = BOLD
            ws.column_dimensions[letter].width = 14
            per_cell = defaultdict(list)
            for i in judged:
                if hints[i].column == col:
                    per_cell[hints[i].row].append(score(i, r))
            for row, values in per_cell.items():
                ws[f"{letter}{row}"] = _avg(values)

    # 2. Ranking
    rk = wb.create_sheet("Ranking")
    prompt_rows = []
    for step in sorted({hints[i].step for i in first if hints[i].is_prompt_step}):
        group = [i for i in first if hints[i].step == step]
        follow = [score(i) for i in judged if hints[i].step == step and hints[i].attempt > 1]
        by_model = [_avg(score(i) for i in group if hints[i].model == m) for m in MODEL_COLUMNS.values()]
        by_round = [_pct(_avg(score(i, r) for i in group)) for r in numbers]
        m = _avg(score(i) for i in group)
        prompt_rows.append([hints[group[0]].prompt_id, step, m, _pct(m), *by_round, *by_model, len(group),
                            _avg(follow) if follow else ""])
    prompt_rows.sort(key=lambda r: -(r[2] or 0))
    for rank, row in enumerate(prompt_rows, start=1):
        row.insert(0, rank)
    rounds_text = f"average of {len(numbers)} scoring rounds" if len(numbers) > 1 else "1 scoring round"
    rk["A1"] = f"Prompts S0–S7: first hints on all 8 test cases, default settings, {rounds_text} (best first)"
    rk["A1"].font = Font(bold=True, size=12)
    nxt = _write_table(rk, 2, ["Rank", "Prompt", "Step", "Mean (0–2)", "Score %",
                               *[f"Score % round {r}" for r in numbers],
                               *[f"Mean {m}" for m in MODEL_COLUMNS.values()],
                               "Hints judged", "T04 2nd/3rd hints (mean)"], prompt_rows,
                       [7, 9, 52, 11, 9, *[10] * len(numbers), 16, 18, 13, 10, 14])

    settings_rows = []
    for step in sorted({hints[i].step for i in first if not hints[i].is_prompt_step}):
        group = [i for i in first if hints[i].step == step]
        h0 = hints[group[0]]
        cases = {hints[i].case for i in group}
        base = [i for i in first if hints[i].is_prompt_step and hints[i].prompt_id == h0.prompt_id
                and hints[i].case in cases]
        m, b = _avg(score(i) for i in group), _avg(score(i) for i in base)
        diff = None if m is None or b is None else round(m - b, 3)
        per_round = []
        for r in numbers:
            mr, br = _avg(score(i, r) for i in group), _avg(score(i, r) for i in base)
            per_round.append(None if mr is None or br is None else round(mr - br, 3))
        settings_rows.append([step, h0.settings, h0.prompt_id, ", ".join(sorted(cases)), m, b, diff,
                              *per_round, len(group)])
    rk.cell(nxt, 1, "Settings steps: compared with their base prompt on the same test cases "
                    "(difference > 0 = the setting made the hints better)").font = Font(bold=True, size=12)
    nxt = _write_table(rk, nxt + 1, ["Step", "Setting", "Base prompt", "Test cases", "Mean (0–2)",
                                     "Base prompt mean", "Difference",
                                     *[f"Difference round {r}" for r in numbers], "Hints judged"], settings_rows)

    crit_rows = []
    for c in criteria:
        row = [c.name]
        for p in [r[1] for r in prompt_rows]:
            row.append(_avg(crit(i, c.name) for i in first if hints[i].is_prompt_step and hints[i].prompt_id == p))
        crit_rows.append(row)
    rk.cell(nxt, 1, f"Mean per criterion and prompt (first hints, all 8 test cases, {rounds_text})").font = \
        Font(bold=True, size=12)
    _write_table(rk, nxt + 1, ["Criterion", *[r[1] for r in prompt_rows]], crit_rows)

    # 3. Every hint, every round, with its scores and reasons
    sc = wb.create_sheet("Scores")
    rows = []
    for i in judged:
        h = hints[i]
        for r in numbers:
            if i not in rounds[r]:
                continue
            v = rounds[r][i]
            m = hint_mean(v)
            rows.append([h.step, h.prompt_id, h.settings or "default", h.case, h.task_id, h.attempt, h.model, h.run,
                         r, h.text, *[v[c.name]["score"] if v[c.name]["score"] is not None else "n/a" for c in criteria],
                         round(m, 3) if m is not None else None, _pct(m),
                         "\n".join(f"{c.name}: {v[c.name]['reason']}" for c in criteria)])
    _write_table(sc, 1, ["Step", "Prompt", "Settings", "Case", "Task", "Hint no.", "Model", "Run", "Scoring round",
                         "Hint", *[c.name for c in criteria], "Mean (0–2)", "Score %", "Judge's reasons"], rows,
                 [30, 8, 16, 7, 7, 8, 16, 6, 9, 60] + [10] * len(criteria) + [10, 9, 80])
    sc.freeze_panes = "K2"

    # 4. Judge info
    info = wb.create_sheet("Judge info")
    lines = [
        ("Judge model", f"{judge.model} ({get_model_config(judge.model).model})"),
        ("Written on", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Scoring rounds", ", ".join(f"round {r}: {len(rounds[r])} of {len(hints)} hints" for r in numbers)),
        ("Criteria used", ", ".join(c.name for c in criteria)),
        ("Left out", "; ".join(f"{k}: {why}" for k, why in LEFT_OUT.items())),
        ("May be 'not applicable'", ", ".join(sorted(MAY_NOT_APPLY)) + " (not counted when they don't apply)"),
        ("Score of a hint", "mean of its criteria (0–2) in one round; across rounds the average of the rounds; "
                            "Score % = mean / 2"),
        ("Cell scores (hint sheet)", "mean over the runs in that cell; one block of 3 columns per round, "
                                     "then the average"),
        ("Tokens (new calls this call)", f"{judge.tokens[0]:,} sent, {judge.tokens[1]:,} received in {judge.new_calls} calls"),
        ("Approx. cost this call", f"${judge.cost():.2f} (cached verdicts cost nothing)"),
        ("Failed", "; ".join(failures) or "none"),
        ("Note", "An AI judge is a first ranking, not a replacement for the team's own scoring: "
                 "compare it with a sample scored by hand."),
    ]
    _write_table(info, 1, ["", ""], [list(x) for x in lines], [28, 120])
    wb.save(out)
    return [(r[0], r[1], r[2], r[3], r[4], r[5:5 + len(numbers)]) for r in prompt_rows]


# --------------------------------------------------------------------------- #

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=str(ROOT / "PromptTesting_Ilaria_filled.xlsx"))
    ap.add_argument("--criteria", default=str(ROOT / "Hint_Evaluation_Criteria.xlsx"))
    ap.add_argument("--judge", default="claude-sonnet", help="a model from config/models.toml")
    ap.add_argument("--output", default=None, help="default: <input>_scored.xlsx")
    ap.add_argument("--limit", type=int, default=None, help="judge only the first N hints (to try it out)")
    ap.add_argument("--workers", type=int, default=4, help="hints judged at the same time")
    ap.add_argument("--round", type=int, default=None,
                    help="scoring round to do (default: the next one not done yet)")
    args = ap.parse_args()

    src = Path(args.input)
    out = Path(args.output) if args.output else src.with_name(src.stem.replace("_filled", "") + "_scored.xlsx")
    criteria = read_criteria(Path(args.criteria))
    gold = {c["id"]: c for c in json.loads((DATA_DIR / "gold_standard_cases.json").read_text(encoding="utf-8"))["cases"]}
    hints = read_hints(src)
    todo = list(enumerate(hints))[: args.limit] if args.limit else list(enumerate(hints))
    judge = Judge(args.judge, criteria)
    messages = {i: user_message(h, gold) for i, h in enumerate(hints)}

    # The round to do: the first one that isn't complete for these hints (or --round).
    round_no = args.round or 1
    while args.round is None and all(judge.cached(messages[i], round_no) for i, _ in todo):
        round_no += 1
    print(f"{len(criteria)} criteria, {len(hints)} hints in {src.name}; scoring round {round_no}: "
          f"judging {len(todo)} with {args.judge}", flush=True)

    failures: list[str] = []
    done = [0]

    def work(item):
        i, h = item
        verdict, error = judge.judge(messages[i], round_no)
        with judge.lock:
            done[0] += 1
            if verdict is None:
                failures.append(f"row {h.row} {h.model} run {h.run}: {error[:150]}")
            if done[0] % 25 == 0 or done[0] == len(todo):
                print(f"  {done[0]}/{len(todo)} judged · new calls {judge.new_calls} · ~${judge.cost():.2f}", flush=True)
        return i, verdict

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, todo))

    # Every round in the cache (for the hints of this run), the one just done included.
    rounds: dict[int, dict[int, dict]] = {}
    r = 1
    while True:
        found = {i: v for i, _ in todo if (v := judge.cached(messages[i], r)) is not None}
        if found:
            rounds[r] = found
        elif r >= round_no:
            break
        r += 1

    ranking = write_results(src, out, hints, rounds, criteria, judge, failures)
    print(f"\nSaved {out}")
    print(f"Tokens this run: {judge.tokens[0]:,} sent, {judge.tokens[1]:,} received · approx. ${judge.cost():.2f}")
    print(f"{len(failures)} failed" + (":" if failures else ""))
    for f in failures[:20]:
        print("  ", f)
    print(f"\nRanking of the prompts (first hints, all 8 cases, rounds {', '.join(map(str, rounds))}):")
    for rank, pid, step, m, pct, per_round in ranking:
        spread = f"  rounds: {' / '.join(per_round)}" if len(per_round) > 1 else ""
        print(f"  {rank}. {pid}  {pct:>4}  (mean {m}){spread}  {step}")


if __name__ == "__main__":
    main()
