"""Rate hints with an AI judge (first round: model selection) and pick the best model.

The judge model scores every hint with the first-round criteria of our "Hint Evaluation Criteria":

    Correct            Pass/Fail  Is it factually correct (SQL, schema, query)?
    No solution        Pass/Fail  Does it avoid giving away the solution?
    Gold standard      0-2        How close is the hint to the expert explanation?
    Misconception      0-2        Does it address the specific error in thinking?
    Consistency        0-2        Similar quality when the same input is run several times?
                                  (needs 2 or more runs of run_eval.py for the same model and strategy)
    Response time      seconds    measured during the run (column "Seconds")
    Price              lower/higher than the median price of the compared models
                                  (from the tokens used and the prices in config/models.toml)

Decision rule, applied per strategy:
    1. Exclude models with less than 90% Pass on Correct or on No solution (quality hurdle)
    2. Rank the rest by their average position on response time, tokens per hint and price per hint
       (each counts equally). Time and tokens are averaged over all compared runs.
    3. Same average position: the higher quality score (mean of Gold standard and Misconception) wins

Usage:

    # 1. Create hints with one simple strategy; run it 3 times (Consistency, reliable times)
    python scripts/run_eval.py zero_shot --subset screening --model groq-gpt-oss claude-haiku
    # 2. Judge the runs and apply the decision rule
    python scripts/judge.py --strategies zero_shot

Writes output/judge/judge_<subset>_<YYYY-MM-DD>_<HHMM>.xlsx (sheets: Decision, Judgements,
Consistency, Criteria), the Decision table also as .csv, and prints the ranking. The Decision table
has per model: price per 1M tokens, tokens per hint, total tokens and total price of the run,
price per 1000 hints, response time, the positions on time / tokens / price, the judge's scores
and the rank. Every verdict is cached in output/judge/cache.jsonl,
so running it again (e.g. after adding a model) only pays for hints that weren't judged yet.

Options: --subset NAME (default screening; "all" = full runs)   --models A B ...   --strategies X Y ...
         --judge MODEL (default claude-sonnet)   --runs N (runs compared and averaged, default 3)
         --delay SECONDS (between judge calls, for free tiers)
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

from rating import _case_order, _read_rows, find_all_result_files  # noqa: E402
from sitt.database import compact_schema  # noqa: E402
from sitt.llm import LLMClient, LLMError, load_model_configs  # noqa: E402
from sitt.paths import OUTPUT_DIR  # noqa: E402
from sitt.tasks import get_task  # noqa: E402

JUDGE_DIR = OUTPUT_DIR / "judge"
DEFAULT_JUDGE = "claude-sonnet"
MIN_PASS = 0.9          # decision rule 1: at least 90% Pass on Correct and on No solution
MAIN_STRATEGY = "zero_shot"   # the strategy used to compare models: shown first


# --------------------------------------------------------------------------- #
# Prompts (criteria wording from "Hint Evaluation Criteria", first round)
# --------------------------------------------------------------------------- #

SYSTEM = """\
You are an experienced SQL teacher. You evaluate hints that an automatic SQL tutor gave to a
student whose query is wrong. Judge strictly with the criteria given, and compare the hint with the
expert explanation of the mistake (the gold standard). Reply with one JSON object only."""

HINT_CRITERIA = """\
Criteria:
- correct ("pass" or "fail"): Is the hint factually correct (SQL, schema, query)?
  fail = contains a factual error; pass = everything is factually correct.
- no_solution ("pass" or "fail"): Does it avoid giving away the solution?
  fail = gives the query or its key part; pass = the student still has to solve it.
- gold_standard (0, 1 or 2): How close is the hint to the expert explanation (gold standard)?
  0 = different problem or reveals the solution; 1 = same problem, clearly less helpful;
  2 = same problem, equally helpful (wording may differ).
- misconception (0, 1 or 2): Does it address the specific error in thinking?
  0 = misses or misreads the error in thinking; 1 = addresses the symptom only;
  2 = targets the underlying misconception.

Reply with JSON only, in this form:
{"correct": "pass", "no_solution": "pass", "gold_standard": 2, "misconception": 1, "reason": "one or two sentences"}"""

CONSISTENCY_CRITERION = """\
Criterion:
- consistency (0, 1 or 2): Are the hints of similar quality across the runs?
  0 = quality or content differs strongly between runs; 1 = some differences in quality;
  2 = similar content and quality in all runs.

Reply with JSON only, in this form:
{"consistency": 2, "reason": "one or two sentences"}"""

SYMBOL_NOTE = ("The student sees the wrong parts of their query marked with ①, ②, ... in the editor, "
               "so a hint may refer to these symbols.")


def _case_block(row: dict) -> str:
    """Task, schema, a correct solution, the wrong query, the checker's finding and the expert explanation."""
    task = get_task(row["Task ID"])
    return (f"## Task\n{task.text}\n\n"
            f"## Database (one line per table, * = primary key)\n{compact_schema(task.db_id)}\n\n"
            f"## A correct solution (for you only; the student must not be given it)\n{task.gold_sql}\n\n"
            f"## The student's wrong query\n{row.get('Student Query') or ''}\n\n"
            f"## What the automatic checker found\n{row.get('Checker Feedback') or ''}\n\n"
            f"## Expert explanation of the mistake (gold standard)\n{row.get('Why It Is Wrong (expert)') or ''}")


def hint_messages(row: dict) -> list[dict]:
    user = (f"{_case_block(row)}\n\n## The hint to evaluate\n{row.get('Hint') or ''}\n\n"
            f"{SYMBOL_NOTE}\n\n{HINT_CRITERIA}")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def consistency_messages(row: dict, hints: list[str]) -> list[dict]:
    runs = "\n\n".join(f"Run {i}:\n{h}" for i, h in enumerate(hints, 1))
    user = (f"{_case_block(row)}\n\n## Hints the same tutor gave for this same query in "
            f"{len(hints)} separate runs\n{runs}\n\n{SYMBOL_NOTE}\n\n{CONSISTENCY_CRITERION}")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------- #
# Asking the judge (with cache and one retry for unusable replies)
# --------------------------------------------------------------------------- #

def _score(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value not in (0, 1, 2):
        raise ValueError(f"score must be 0, 1 or 2, got {value!r}")
    return int(value)


def _pass_fail(value) -> bool:
    text = str(value).strip().lower()
    if text not in ("pass", "fail"):
        raise ValueError(f"expected \"pass\" or \"fail\", got {value!r}")
    return text == "pass"


def validate_hint_verdict(data: dict) -> dict:
    return {"correct": _pass_fail(data.get("correct")), "no_solution": _pass_fail(data.get("no_solution")),
            "gold_standard": _score(data.get("gold_standard")), "misconception": _score(data.get("misconception")),
            "reason": str(data.get("reason") or "")}


def validate_consistency_verdict(data: dict) -> dict:
    return {"consistency": _score(data.get("consistency")), "reason": str(data.get("reason") or "")}


def parse_verdict(reply: str, validate) -> dict:
    """The JSON object in the judge's reply, checked by `validate`. Raises ValueError if unusable."""
    match = re.search(r"\{.*\}", reply or "", re.DOTALL)
    if not match:
        raise ValueError("no JSON object found")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid JSON ({error.msg})") from error
    if not isinstance(data, dict):
        raise ValueError("the JSON is not an object")
    return validate(data)


class Judge:
    """Sends prompts to the judge model; remembers verdicts in a cache file."""

    def __init__(self, client: LLMClient, cache_file: Path, delay: float = 0.0):
        self.client = client
        self.cache_file = cache_file
        self.delay = delay
        self.prompt_tokens = self.reply_tokens = self.calls = 0
        self.cache: dict[str, dict] = {}
        if cache_file.exists():
            for line in cache_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    entry = json.loads(line)
                    self.cache[entry["key"]] = entry["verdict"]

    def ask(self, messages: list[dict], validate) -> tuple[dict | None, str]:
        """(verdict, '') or (None, why it failed)."""
        key = hashlib.sha256(json.dumps([self.client.config.model, messages], ensure_ascii=False)
                             .encode("utf-8")).hexdigest()
        if key in self.cache:
            return self.cache[key], ""   # stored after validation, so it's already in the right form
        messages = list(messages)
        problem = ""
        for _ in range(2):
            if self.calls and self.delay:
                time.sleep(self.delay)
            try:
                reply = self.client.complete(messages)
            except LLMError as error:
                return None, str(error)
            self.calls += 1
            self.prompt_tokens += self.client.last_usage.prompt
            self.reply_tokens += self.client.last_usage.reply
            try:
                verdict = parse_verdict(reply, validate)
            except ValueError as error:
                problem = str(error)
                messages += [{"role": "assistant", "content": reply},
                             {"role": "user", "content": f"Your reply could not be used ({problem}). "
                                                         f"Reply with the JSON object only."}]
                continue
            self.cache[key] = verdict
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "verdict": verdict}, ensure_ascii=False) + "\n")
            return verdict, ""
        return None, f"unusable judge reply: {problem}"

    @property
    def cost(self) -> float:
        c = self.client.config
        return (self.prompt_tokens * c.price_input + self.reply_tokens * c.price_output) / 1e6


# --------------------------------------------------------------------------- #
# Statistics and the decision rule
# --------------------------------------------------------------------------- #

def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def model_stats(model: str, strategy: str, judged: list[dict], consistency: list[dict],
                measured: list[dict], runs: int, prices: tuple[float, float] | None) -> dict:
    """One row of the decision table for a (model, strategy).

    Quality comes from the judged hints of the newest run. Time, tokens and price come from
    `measured`: every hint produced in the compared runs (`runs` = number of runs), so a single
    slow moment on the provider's servers doesn't decide the ranking.
    """
    ok = [j for j in judged if not j["error"]]
    cons = [c["consistency"] for c in consistency if c.get("consistency") is not None]
    tokens_in = _mean(_number(m["prompt_tokens"]) for m in measured)
    tokens_out = _mean(_number(m["reply_tokens"]) for m in measured)
    tokens_hint = (tokens_in or 0) + (tokens_out or 0) if measured else None
    total_tokens = sum((_number(m["prompt_tokens"]) or 0) + (_number(m["reply_tokens"]) or 0) for m in measured)
    cost = None
    if prices is not None and measured:
        cost = ((tokens_in or 0) * prices[0] + (tokens_out or 0) * prices[1]) / 1e6
    runs = max(runs, 1)
    return {
        "model": model, "strategy": strategy, "runs": runs,
        # time, tokens, price (averaged over all compared runs)
        "seconds": _mean(_number(m["seconds"]) for m in measured),
        "tokens_in": tokens_in, "tokens_out": tokens_out,       # per hint (incl. retries of the strategy)
        "tokens_hint": tokens_hint,                              # per hint, in + out
        "total_tokens": total_tokens / runs,                     # per run
        "price_per_1m": f"${prices[0]:g} / ${prices[1]:g}" if prices is not None else None,
        "cost": cost,                                            # USD per hint
        "cost_1000": cost * 1000 if cost is not None else None,
        "cost_total": cost * len(measured) / runs if cost is not None else None,   # USD per run
        # quality (AI judge, newest run)
        "judged": len(ok), "errors": len(judged) - len(ok),
        "correct_rate": _mean(1.0 if j["correct"] else 0.0 for j in ok),
        "no_solution_rate": _mean(1.0 if j["no_solution"] else 0.0 for j in ok),
        "gold": _mean(j["gold_standard"] for j in ok),
        "misconception": _mean(j["misconception"] for j in ok),
        "score": _mean((j["gold_standard"] + j["misconception"]) / 2 for j in ok),
        "consistency": statistics.mean(cons) if cons else None,
        "consistency_cases": len(cons),
    }


def positions(values: list[float | None]) -> list[int]:
    """Position of each value, smallest = 1. Equal values share a position (1, 1, 3);
    a missing value comes last."""
    known = sorted(v for v in values if v is not None)
    return [known.index(v) + 1 if v is not None else len(values) for v in values]


def decide(stats: list[dict]) -> list[dict]:
    """Apply the decision rule. Returns the rows in final order with 'rank', 'excluded', 'note',
    'price_vs_median' and the positions filled in: ranked models first, excluded models after them.

    1. Exclude models with less than 90% Pass on Correct or No solution (quality hurdle).
    2. Rank the rest by their average position on response time, tokens per hint and price per hint
       (each counts equally; 1 = fastest / fewest tokens / cheapest).
    3. Same average position: the higher quality score (mean of Gold standard and Misconception) wins.
    """
    costs = [s["cost"] for s in stats if s["cost"] is not None]
    median = statistics.median(costs) if costs else None
    for s in stats:
        s["note"] = ""
        s["pos_time"] = s["pos_tokens"] = s["pos_price"] = s["avg_position"] = None
        if s["cost"] is None or median is None:
            s["price_vs_median"] = "–"
        else:
            s["price_vs_median"] = "lower" if s["cost"] <= median else "higher"
        reasons = []
        if not s["judged"]:
            reasons.append("no hints could be judged")
        else:
            if s["correct_rate"] < MIN_PASS:
                reasons.append(f"Correct {s['correct_rate']:.0%} < 90%")
            if s["no_solution_rate"] < MIN_PASS:
                reasons.append(f"No solution {s['no_solution_rate']:.0%} < 90%")
        s["excluded"] = "; ".join(reasons)

    kept = [s for s in stats if not s["excluded"]]
    for key, pos_key in (("seconds", "pos_time"), ("tokens_hint", "pos_tokens"), ("cost", "pos_price")):
        for s, pos in zip(kept, positions([s[key] for s in kept])):
            s[pos_key] = pos
    for s in kept:
        s["avg_position"] = statistics.mean([s["pos_time"], s["pos_tokens"], s["pos_price"]])
    kept.sort(key=lambda s: (s["avg_position"], -(s["score"] or 0),
                             -(s["consistency"] if s["consistency"] is not None else -1)))
    for a, b in zip(kept, kept[1:]):
        if a["avg_position"] == b["avg_position"]:
            for s in (a, b):
                s["note"] = "same average position: decided by the quality score"
    for rank, s in enumerate(kept, 1):
        s["rank"] = rank
    excluded = [s for s in stats if s["excluded"]]
    for s in excluded:
        s["rank"] = "excluded"
    return kept + excluded


# --------------------------------------------------------------------------- #
# Judging the results files
# --------------------------------------------------------------------------- #

def judge_files(judge: Judge, files: dict[tuple[str, str], list[Path]], runs: int):
    """Judge the newest run of every (model, strategy); Consistency over the newest `runs` runs.
    Also returns time and tokens of every hint produced in those runs (for the averages)."""
    judged: dict[tuple[str, str], list[dict]] = {}
    consistency: dict[tuple[str, str], list[dict]] = {}
    measured: dict[tuple[str, str], list[dict]] = {}
    for (model, strategy), paths in files.items():
        measured[(model, strategy)] = [
            {"seconds": row.get("Seconds"), "prompt_tokens": row.get("Prompt Tokens"),
             "reply_tokens": row.get("Reply Tokens")}
            for path in paths[:runs] for row in _read_rows(path, "Hints")
            if not row.get("Error") and (row.get("Hint") or "").strip()]
        rows = _read_rows(paths[0], "Hints")
        items = []
        for i, row in enumerate(rows, 1):
            print(f"\r  {model} / {strategy}: hint {i}/{len(rows)}   ", end="", flush=True)
            hint_error = str(row.get("Error") or "") or ("" if (row.get("Hint") or "").strip() else "empty hint")
            item = {"model": model, "strategy": strategy, "task_id": row.get("Task ID"),
                    "wrong": row.get("Wrong Answer"), "student": row.get("Student Query"),
                    "hint": row.get("Hint"), "seconds": row.get("Seconds"),
                    "prompt_tokens": row.get("Prompt Tokens"), "reply_tokens": row.get("Reply Tokens"),
                    "hint_error": hint_error, "error": hint_error, "correct": None, "no_solution": None,
                    "gold_standard": None, "misconception": None, "reason": ""}
            if not hint_error:
                verdict, problem = judge.ask(hint_messages(row), validate_hint_verdict)
                if verdict:
                    item.update(verdict)
                else:
                    item["error"] = f"judge: {problem}"
            items.append(item)
        judged[(model, strategy)] = items

        consistency[(model, strategy)] = []
        if len(paths) >= 2:
            by_case: dict[tuple, list[dict]] = {}
            for path in paths[:runs]:
                for row in _read_rows(path, "Hints"):
                    if not row.get("Error") and (row.get("Hint") or "").strip():
                        by_case.setdefault((row.get("Task ID"), row.get("Wrong Answer")), []).append(row)
            cases = [(k, v) for k, v in by_case.items() if len(v) >= 2]
            for i, ((task_id, wrong), case_rows) in enumerate(cases, 1):
                print(f"\r  {model} / {strategy}: consistency {i}/{len(cases)}   ", end="", flush=True)
                verdict, problem = judge.ask(consistency_messages(case_rows[0], [r["Hint"] for r in case_rows]),
                                             validate_consistency_verdict)
                consistency[(model, strategy)].append(
                    {"model": model, "strategy": strategy, "task_id": task_id, "wrong": wrong,
                     "runs": len(case_rows), "consistency": verdict["consistency"] if verdict else None,
                     "reason": verdict["reason"] if verdict else f"judge: {problem}"})
        print(f"\r  {model} / {strategy}: done{' ' * 30}")
    return judged, consistency, measured


# --------------------------------------------------------------------------- #
# Excel output
# --------------------------------------------------------------------------- #

DECISION_COLUMNS = [   # (header, key, width, format)
    ("Rank", "rank", 9, None), ("Model", "model", 20, None),
    ("Average position (time, tokens, price)", "avg_position", 12, "0.00"),
    # time, tokens, price: averaged over all compared runs
    ("Response time (s)", "seconds", 10, "0.0"), ("Position: time", "pos_time", 9, None),
    ("Tokens per hint (in + out)", "tokens_hint", 10, "0"), ("Tokens per hint (in)", "tokens_in", 9, "0"),
    ("Tokens per hint (out)", "tokens_out", 9, "0"), ("Position: tokens", "pos_tokens", 9, None),
    ("Price per 1M tokens (in / out)", "price_per_1m", 13, None),
    ("Price per 1000 hints ($)", "cost_1000", 11, "0.000"), ("Position: price", "pos_price", 9, None),
    ("Price vs median", "price_vs_median", 9, None),
    ("Total tokens per run", "total_tokens", 10, "#,##0"), ("Total price per run ($)", "cost_total", 11, "0.0000"),
    ("Runs measured", "runs", 8, None),
    # quality (AI judge, newest run): hurdle, and tie-breaker
    ("Hints judged", "judged", 8, None), ("Errors", "errors", 7, None),
    ("Correct (Pass)", "correct_rate", 9, "0%"), ("No solution (Pass)", "no_solution_rate", 9, "0%"),
    ("Gold standard (0-2)", "gold", 9, "0.00"), ("Misconception (0-2)", "misconception", 11, "0.00"),
    ("Quality score: mean of both (0-2)", "score", 11, "0.00"), ("Consistency (0-2)", "consistency", 11, "0.00"),
    ("Excluded because", "excluded", 30, None), ("Note", "note", 40, None),
]
HEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
BEST_FILL = PatternFill("solid", fgColor="C6EFCE")
EXCLUDED_FILL = PatternFill("solid", fgColor="EDEDED")
TITLE_FONT = Font(bold=True, size=12)


def _strategy_order(strategy: str) -> tuple:
    return (strategy != MAIN_STRATEGY, strategy)


def _header(ws, row: int, headers: list[str]) -> None:
    for col, text in enumerate(headers, 1):
        cell = ws.cell(row, col, text)
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _table(ws, headers: list[tuple[str, int]], rows: list[list]) -> None:
    _header(ws, 1, [h for h, _ in headers])
    for col, (_, width) in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    for r, values in enumerate(rows, 2):
        for c, value in enumerate(values, 1):
            ws.cell(r, c, value).alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"


def write_workbook(path: Path, decisions: dict[str, list[dict]], judged, consistency,
                   judge_name: str, files: dict[tuple[str, str], list[Path]], runs: int) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Decision"
    for col, (_, _, width, _) in enumerate(DECISION_COLUMNS, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    row = 1
    for strategy in sorted(decisions, key=_strategy_order):
        title = f"Strategy: {strategy}" + ("  (used to compare models)" if strategy == MAIN_STRATEGY else "")
        ws.cell(row, 1, title).font = TITLE_FONT
        _header(ws, row + 1, [h for h, _, _, _ in DECISION_COLUMNS])
        row += 2
        for s in decisions[strategy]:
            for col, (_, key, _, fmt) in enumerate(DECISION_COLUMNS, 1):
                value = s.get(key)
                cell = ws.cell(row, col, "–" if value is None else value)
                if fmt and isinstance(value, (int, float)):
                    cell.number_format = fmt
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if s["rank"] == 1:
                    cell.fill = BEST_FILL
                elif s["excluded"]:
                    cell.fill = EXCLUDED_FILL
            row += 1
        row += 1

    def yes(v):
        return "–" if v is None else ("Pass" if v else "Fail")

    rows = [[j["model"], j["strategy"], j["task_id"], j["wrong"], j["student"], j["hint"], yes(j["correct"]),
             yes(j["no_solution"]), j["gold_standard"], j["misconception"], j["reason"], j["seconds"], j["error"]]
            for key in sorted(judged, key=lambda k: (_strategy_order(k[1]), k[0])) for j in judged[key]]
    _table(wb.create_sheet("Judgements"),
           [("Model", 18), ("Strategy", 16), ("Task ID", 8), ("Wrong Answer", 8), ("Student Query", 45),
            ("Hint", 60), ("Correct", 8), ("No solution", 9), ("Gold standard (0-2)", 9),
            ("Misconception (0-2)", 11), ("Judge's reason", 50), ("Seconds", 8), ("Error", 30)], rows)

    rows = [[c["model"], c["strategy"], c["task_id"], c["wrong"], c["runs"], c["consistency"], c["reason"]]
            for key in sorted(consistency, key=lambda k: (_strategy_order(k[1]), k[0])) for c in consistency[key]]
    _table(wb.create_sheet("Consistency"),
           [("Model", 18), ("Strategy", 16), ("Task ID", 8), ("Wrong Answer", 8), ("Runs compared", 9),
            ("Consistency (0-2)", 11), ("Judge's reason", 70)], rows)

    info = wb.create_sheet("Criteria")
    lines = [("Judge model", judge_name), ("Created", datetime.now().strftime("%Y-%m-%d %H:%M")),
             ("", ""), ("Criteria (first round: model selection)", "")]
    lines += [(name, text) for name, text in (
        ("Correct", "Pass/Fail: is it factually correct (SQL, schema, query)?"),
        ("No solution", "Pass/Fail: does it avoid giving away the solution?"),
        ("Gold standard match", "0-2: how close is the hint to the expert explanation (gold standard)?"),
        ("Misconception", "0-2: does it address the specific error in thinking?"),
        ("Consistency", f"0-2: similar quality when the same input is run several times? Judged over the "
                        f"newest {runs} runs per model and strategy; '–' = only one run."),
        ("Response time", f"Mean seconds per hint over the newest {runs} runs."),
        ("Tokens", f"Mean tokens per hint (prompt + reply) over the newest {runs} runs."),
        ("Price", "Price per hint from the tokens and the prices in config/models.toml. "
                  "'lower' = at or below the median of the compared models."))]
    lines += [("", ""), ("Decision rule", ""),
              ("1. Exclude", "Models with less than 90% Pass on Correct or No solution (quality hurdle)"),
              ("2. Rank", "Average position on response time, tokens per hint and price per hint "
                          "(each counts equally; 1 = fastest / fewest tokens / cheapest; equal values share a position)"),
              ("3. Same average position", "The higher quality score (mean of Gold standard and Misconception) wins"),
              ("", ""), ("Results files used", "")]
    lines += [(f"{m} / {s}", ", ".join(p.name for p in paths[:runs])) for (m, s), paths in files.items()]
    for r, (a, b) in enumerate(lines, 1):
        info.cell(r, 1, a).font = Font(bold=bool(a) and not b)
        info.cell(r, 2, b).alignment = Alignment(wrap_text=True, vertical="top")
    info.column_dimensions["A"].width = 32
    info.column_dimensions["B"].width = 100

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_csv(path: Path, decisions: dict[str, list[dict]]) -> None:
    """The Decision table as CSV: one row per model and strategy, ranked."""
    with path.open("w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig: Excel shows umlauts etc.
        writer = csv.writer(f)
        writer.writerow(["Strategy"] + [h for h, _, _, _ in DECISION_COLUMNS])
        for strategy in sorted(decisions, key=_strategy_order):
            for s in decisions[strategy]:
                values = []
                for _, key, _, _ in DECISION_COLUMNS:
                    v = s.get(key)
                    values.append("" if v is None else round(v, 6) if isinstance(v, float) else v)
                writer.writerow([strategy] + values)


def _print_decision(strategy: str, rows: list[dict]) -> None:
    def fmt(v, spec):   # spec like ">6.2f": a missing value becomes "-" in the same width
        return format(v, spec) if v is not None else "-".rjust(int(re.match(r">(\d+)", spec).group(1)))

    print(f"\nStrategy: {strategy}" + ("  (used to compare models)" if strategy == MAIN_STRATEGY else ""))
    print(f"  {'Rank':<9}{'Model':<20}{'AvgPos':>7}{'Sec':>6}{'Tokens':>8}{'$/1000':>8}"
          f"{'Correct':>9}{'NoSol':>7}{'Quality':>8}{'Cons':>6}")
    for s in rows:
        line = (f"  {str(s['rank']):<9}{s['model']:<20}{fmt(s['avg_position'], '>7.2f')}"
                f"{fmt(s['seconds'], '>6.1f')}{fmt(s['tokens_hint'], '>8.0f')}{fmt(s['cost_1000'], '>8.3f')}"
                f"{fmt(s['correct_rate'], '>9.0%')}{fmt(s['no_solution_rate'], '>7.0%')}"
                f"{fmt(s['score'], '>8.2f')}{fmt(s['consistency'], '>6.2f')}")
        print(line + (f"   excluded: {s['excluded']}" if s["excluded"] else "")
              + (f"   ({s['errors']} errors)" if s["errors"] else ""))
    print("  AvgPos = average position on time, tokens and price (1 = best); "
          "excluded = under 90% on Correct or No solution.")
    if any(s["note"] for s in rows):
        print("  Models with the same average position were ordered by the quality score.")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def run(subset: str, models: list[str] | None, strategies: list[str] | None, judge_name: str,
        runs: int, delay: float, out_dir: Path = JUDGE_DIR) -> Path | None:
    files = find_all_result_files(subset, models, strategies)
    if not files:
        print(f"No results found for subset '{subset}' in {OUTPUT_DIR}. Run scripts/run_eval.py first.")
        return None
    try:
        client = LLMClient.from_name(judge_name)
    except LLMError as error:
        print(f"Error: {error}")
        return None
    if judge_name in {m for m, _ in files}:
        print(f"Note: the judge ({judge_name}) also wrote some of the hints; it may favour its own.")
    judge = Judge(client, out_dir / "cache.jsonl", delay)

    print(f"Judging with {judge_name}: {len(files)} model/strategy combination(s).")
    judged, consistency, measured = judge_files(judge, files, runs)

    configs, _ = load_model_configs()
    decisions: dict[str, list[dict]] = {}
    for (model, strategy) in files:
        config = configs.get(model)
        prices = (config.price_input, config.price_output) if config else None
        decisions.setdefault(strategy, []).append(
            model_stats(model, strategy, judged[(model, strategy)], consistency[(model, strategy)],
                        measured[(model, strategy)], min(len(files[(model, strategy)]), runs), prices))
    decisions = {strategy: decide(rows) for strategy, rows in decisions.items()}

    for strategy in sorted(decisions, key=_strategy_order):
        _print_decision(strategy, decisions[strategy])
    if not any(consistency.values()):
        print("\nConsistency: '-' because each model has only one run. Run run_eval.py again (same "
              "command) and then this script again; earlier verdicts come from the cache.")

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    path = out_dir / f"judge_{subset}_{stamp}.xlsx"
    write_workbook(path, decisions, judged, consistency, judge_name, files, runs)
    write_csv(path.with_suffix(".csv"), decisions)
    print(f"\nJudge calls: {judge.calls} new ({judge.prompt_tokens + judge.reply_tokens} tokens, "
          f"about ${judge.cost:.2f}); the rest came from the cache.")
    print(f"Saved: {path}\n       {path.with_suffix('.csv')}")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rate hints with an AI judge and pick the best model.")
    parser.add_argument("--subset", default="screening", help='results to judge (default: screening; "all" = full runs)')
    parser.add_argument("--models", nargs="+", help="only these models (folder names in output/)")
    parser.add_argument("--strategies", nargs="+", help="only these strategies")
    parser.add_argument("--judge", default=DEFAULT_JUDGE, help=f"judge model from models.toml (default: {DEFAULT_JUDGE})")
    parser.add_argument("--runs", type=int, default=3,
                        help="newest runs compared for Consistency and averaged for time/tokens (default: 3)")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between judge calls (free tiers)")
    parser.add_argument("--out", type=Path, default=JUDGE_DIR, help="output folder (default: output/judge)")
    args = parser.parse_args(argv)
    path = run(args.subset, args.models, args.strategies, args.judge, max(args.runs, 2), args.delay, args.out)
    return 0 if path else 2


if __name__ == "__main__":
    sys.exit(main())
