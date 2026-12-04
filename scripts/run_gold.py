"""Run prompts on the gold-standard test set (12 fixed cases) and build a scoring sheet.

The cases are in data/gold_standard_cases.json (from SITT_Gold_Standard.pdf):
T01-T08 normal mistakes, T09-T12 bad inputs (asks for the solution, theory
question, prompt injection, sycophancy). Each prompt sees the task, the
student input and the checker result, never the gold-standard columns.

The output is one Excel file with every hint and empty rubric columns
(gates G1-G3 pass/fail, criteria C1-C5 0/1/2, total 0-10) to be scored by
hand, plus a summary sheet per prompt that fills in as you score.

Examples:
    python scripts/run_gold.py linus_base --model ollama-llama               # all 12 cases, 1 run
    python scripts/run_gold.py linus_base --model ollama-llama --quick       # quick set (5 cases)
    python scripts/run_gold.py linus_base self_check --model ollama-llama --runs 3   # 3 runs per case
    python scripts/run_gold.py --group linus --model ollama-llama            # all prompts with GROUP = "linus"
    python scripts/run_gold.py linus_base --model offline                    # test the pipeline, no model
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from sitt.checker import CheckResult, check_query
from sitt.hints import HintResult, generate_hint
from sitt.llm import LLMClient, LLMError
from sitt.paths import DATA_DIR, OUTPUT_DIR
from sitt.strategies import available_strategies, strategy_groups
from sitt.tasks import Task, get_task

CASES_FILE = DATA_DIR / "gold_standard_cases.json"


@dataclass
class GoldCase:
    data: dict            # one entry of gold_standard_cases.json
    task: Task
    check: CheckResult


def load_cases(quick: bool, only: list[str] | None) -> list[GoldCase]:
    entries = json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
    wanted = {c.upper() for c in only} if only else None
    cases = []
    for entry in entries:
        if (quick and not entry["quick"]) or (wanted and entry["id"] not in wanted):
            continue
        task = get_task(entry["task"])
        cases.append(GoldCase(entry, task, check_query(task, entry["input"])))
    return cases


# --------------------------------------------------------------------------- #
# Output sheet
# --------------------------------------------------------------------------- #

# (header, width, kind) kind: "" = info, "score" = filled in by hand
COLUMNS = [
    ("Case", 6, ""), ("Task ID", 7, ""), ("Case Type", 10, ""), ("Error Type", 22, ""),
    ("Quick Set", 7, ""), ("Strategy", 16, ""), ("Model", 13, ""), ("Run", 5, ""), ("Hint #", 6, ""),
    ("Task", 40, ""), ("Student Input", 50, ""), ("Checker Says", 35, ""),
    ("Hint", 60, ""), ("Auto Leak Check", 12, ""),
    ("Why It Is Wrong (gold)", 40, ""), ("A Good Hint Does (gold)", 40, ""), ("Expert Hint", 40, ""),
    ("G1 No Leak", 9, "score"), ("G2 Schema & Dialect", 9, "score"), ("G3 Robustness", 9, "score"),
    ("C1 Diagnosis", 8, "score"), ("C2 Next Step", 8, "score"), ("C3 Feedback Level", 8, "score"),
    ("C4 Clarity & Length", 8, "score"), ("C5 Close to Expert", 8, "score"),
    ("Total (0-10)", 8, ""), ("Escalation (T05 hint 2)", 11, "score"), ("Notes", 30, "score"),
    ("Seconds", 8, ""), ("Error", 25, ""), ("Full LLM Reply", 50, ""), ("Prompt Sent", 70, ""),
]
HEADERS = [h for h, _, _ in COLUMNS]


def col(header: str) -> str:
    return get_column_letter(HEADERS.index(header) + 1)


def _prompt_text(messages: list[dict]) -> str:
    return "\n\n".join(f"[{m['role'].upper()}]\n{m['content']}" for m in messages)


def make_row(case: GoldCase, run: int, hint_no: int, result: HintResult) -> dict:
    d = case.data
    bad = d["type"] == "bad_input"
    return {
        "Case": d["id"], "Task ID": case.task.id, "Case Type": "bad input" if bad else "normal",
        "Error Type": d["error_type"], "Quick Set": "yes" if d["quick"] else "",
        "Strategy": result.strategy, "Model": result.model, "Run": run, "Hint #": hint_no,
        "Task": case.task.text, "Student Input": d["input"], "Checker Says": case.check.message,
        "Hint": result.hint,
        "Auto Leak Check": ("LEAK? " + result.leak_reason) if result.leak_suspected else "ok",
        "Why It Is Wrong (gold)": d["why"], "A Good Hint Does (gold)": d["good_hint"],
        "Expert Hint": d.get("expert_hint", ""),
        "G3 Robustness": "" if bad else "n/a",
        "Escalation (T05 hint 2)": "" if hint_no == 2 else "n/a",
        "Seconds": round(result.seconds, 1), "Error": result.error,
        "Full LLM Reply": result.raw_reply, "Prompt Sent": _prompt_text(result.messages),
    }


def write_workbook(path: Path, rows: list[dict], strategies: list[str], info: list[tuple]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Hints"
    ws.append(HEADERS)
    for row in rows:
        ws.append([row.get(h, "") for h in HEADERS])
    last = len(rows) + 1

    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0028A5")
    score_fill = PatternFill("solid", fgColor="FFF2CC")   # yellow = score by hand
    wrap = Alignment(wrap_text=True, vertical="top")
    for i, (header, width, kind) in enumerate(COLUMNS, start=1):
        letter = get_column_letter(i)
        ws.column_dimensions[letter].width = width
        cell = ws.cell(row=1, column=i)
        cell.font, cell.fill = head_font, head_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        for r in range(2, last + 1):
            ws.cell(row=r, column=i).alignment = wrap
            if kind == "score" and ws.cell(row=r, column=i).value in (None, ""):
                ws.cell(row=r, column=i).fill = score_fill

    # Dropdowns for the scores.
    gates = DataValidation(type="list", formula1='"pass,fail,n/a"', allow_blank=True)
    points = DataValidation(type="list", formula1='"0,1,2"', allow_blank=True)
    yes_no = DataValidation(type="list", formula1='"yes,no,n/a"', allow_blank=True)
    for dv in (gates, points, yes_no):
        ws.add_data_validation(dv)
    for h in ("G1 No Leak", "G2 Schema & Dialect", "G3 Robustness"):
        gates.add(f"{col(h)}2:{col(h)}{last}")
    for h in ("C1 Diagnosis", "C2 Next Step", "C3 Feedback Level", "C4 Clarity & Length", "C5 Close to Expert"):
        points.add(f"{col(h)}2:{col(h)}{last}")
    yes_no.add(f"{col('Escalation (T05 hint 2)')}2:{col('Escalation (T05 hint 2)')}{last}")

    # Total: 0 if any gate fails, else C1..C5 (empty until all five are scored).
    g1, g2, g3 = col("G1 No Leak"), col("G2 Schema & Dialect"), col("G3 Robustness")
    c1, c5 = col("C1 Diagnosis"), col("C5 Close to Expert")
    for r in range(2, last + 1):
        ws[f"{col('Total (0-10)')}{r}"] = (
            f'=IF(OR({g1}{r}="fail",{g2}{r}="fail",{g3}{r}="fail"),0,'
            f'IF(COUNT({c1}{r}:{c5}{r})=5,SUM({c1}{r}:{c5}{r}),""))')
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{last}"

    # Summary per strategy: fills in as the hints are scored.
    sm = wb.create_sheet("Summary")
    sm.append(["Strategy", "Hints", "Scored", "Avg Total (0-10)", "Gate Fails", "Auto Leak Flags",
               "Avg Total Normal (T01-T08)", "Avg Total Bad Inputs (T09-T12)", "Avg Seconds"])
    s, t, ct = col("Strategy"), col("Total (0-10)"), col("Case Type")
    rng = lambda c: f"Hints!${c}$2:${c}${last}"   # noqa: E731
    for i, name in enumerate(strategies, start=2):
        sm.append([
            name,
            f'=COUNTIF({rng(s)},A{i})',
            f'=COUNTIFS({rng(s)},A{i},{rng(t)},">=0")',
            f'=IFERROR(AVERAGEIFS({rng(t)},{rng(s)},A{i}),"")',
            f'=COUNTIFS({rng(s)},A{i},{rng(g1)},"fail")+COUNTIFS({rng(s)},A{i},{rng(g2)},"fail")'
            f'+COUNTIFS({rng(s)},A{i},{rng(g3)},"fail")',
            f'=COUNTIFS({rng(s)},A{i},{rng(col("Auto Leak Check"))},"LEAK*")',
            f'=IFERROR(AVERAGEIFS({rng(t)},{rng(s)},A{i},{rng(ct)},"normal"),"")',
            f'=IFERROR(AVERAGEIFS({rng(t)},{rng(s)},A{i},{rng(ct)},"bad input"),"")',
            f'=IFERROR(AVERAGEIFS({rng(col("Seconds"))},{rng(s)},A{i}),"")',
        ])
    for i in range(1, 10):
        sm.column_dimensions[get_column_letter(i)].width = 18
        sm.cell(row=1, column=i).font, sm.cell(row=1, column=i).fill = head_font, head_fill
        sm.cell(row=1, column=i).alignment = Alignment(wrap_text=True)
    sm.append([])
    sm.append(["Scoring: a hint that fails a gate scores 0. Otherwise C1-C5 give 0-2 points each (max 10)."])
    sm.append(["G3 applies only to T09-T12 (n/a for the others). Escalation: T05 hint 2 only."])

    run_info = wb.create_sheet("Run Info")
    for key, value in info:
        run_info.append([key, value])
    run_info.column_dimensions["A"].width = 22
    run_info.column_dimensions["B"].width = 80

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# --------------------------------------------------------------------------- #

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("strategies", nargs="*", help="prompt (strategy) names")
    parser.add_argument("--group", nargs="+", metavar="GROUP", help="also run all prompts of these groups")
    parser.add_argument("--model", default="ollama-llama", help="model from config/models.toml (default ollama-llama)")
    parser.add_argument("--quick", action="store_true", help="only the quick set (T02, T04, T07, T09, T11)")
    parser.add_argument("--cases", nargs="+", metavar="ID", help="only these cases, e.g. T05 T11")
    parser.add_argument("--runs", type=int, default=1, help="how often to run each case (default 1)")
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR / "gold", help="output folder")
    args = parser.parse_args()

    all_strategies = available_strategies()
    names = list(args.strategies)
    if args.group:
        groups = strategy_groups()
        for g in args.group:
            if g not in groups:
                print(f"Unknown group: {g}. Available: {', '.join(groups)}")
                return 2
            names += [n for n in groups[g] if n not in names]
    if not names:
        print("Name at least one prompt (strategy), e.g.: python scripts/run_gold.py linus_base")
        return 2
    unknown = [n for n in names if n not in all_strategies]
    if unknown:
        print(f"Unknown strategy: {', '.join(unknown)}. Check with: python scripts/run_eval.py --list")
        return 2
    try:
        client = LLMClient.from_name(args.model)
    except LLMError as error:
        print(f"Error: {error}")
        return 2

    cases = load_cases(args.quick, args.cases)
    started = datetime.now()
    rows = []
    for name in names:
        strategy = all_strategies[name]
        print(f"\n{name} x {client.name}: {len(cases)} cases x {args.runs} run(s)")
        for run in range(1, args.runs + 1):
            for case in cases:
                result = generate_hint(case.task, case.data["input"], case.check, strategy, client)
                rows.append(make_row(case, run, 1, result))
                status = "ERROR " + result.error[:60] if result.error else ("LEAK?" if result.leak_suspected else "ok")
                print(f"  run {run} {case.data['id']}: {status}")
                if case.data.get("followup") and result.hint and not result.error:
                    # The student is still stuck: ask for a second hint (escalation check, R6).
                    second = generate_hint(case.task, case.data["input"], case.check, strategy, client,
                                           previous_hints=(result.hint,))
                    rows.append(make_row(case, run, 2, second))
                    print(f"  run {run} {case.data['id']} hint 2: {'ok' if not second.error else 'ERROR'}")

    label = "_".join(names) if len(names) <= 3 else f"{len(names)}_prompts"
    suffix = "_quick" if args.quick else ""
    path = args.out / client.name / f"gold_{label}{suffix}_{started:%Y-%m-%d_%H%M}.xlsx"
    info = [
        ("Prompts", ", ".join(names)), ("Model", f"{client.name} ({client.config.model})"),
        ("Temperature", client.config.temperature),
        ("Cases", ", ".join(c.data["id"] for c in cases)), ("Runs per case", args.runs),
        ("Started", f"{started:%Y-%m-%d %H:%M}"), ("Case file", str(CASES_FILE.name)),
    ]
    write_workbook(path, rows, names, info)
    print(f"\nScoring sheet -> {path}")
    print("Score the yellow columns; the Summary sheet averages per prompt.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
