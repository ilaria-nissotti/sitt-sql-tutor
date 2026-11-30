"""Evaluate prompting strategies (and models) on the evaluation set.

For every wrong query in the evaluation set (30 tasks x 3 wrong answers = 90
cases), the script checks the query, asks the LLM for a hint, and writes one
Excel file per strategy, in one folder per model:

    output/<model>/<strategy>_<YYYY-MM-DD>_<HHMM>.xlsx

Each row holds the task, the wrong query, the checker's feedback, the expert
explanation of the mistake, the hint, an automatic leak check, and empty
columns for rating the hint by hand.

Examples:
    python scripts/run_eval.py --list                              # show strategies and models
    python scripts/run_eval.py                                     # all strategies, default model
    python scripts/run_eval.py zero_shot few_shot                  # only these strategies
    python scripts/run_eval.py few_shot --model groq-gpt-oss gemini-flash   # compare models
    python scripts/run_eval.py zero_shot --tasks E1 E7 --limit 5   # quick test on a few cases
    python scripts/run_eval.py zero_shot few_shot --subset screening --model groq-gpt-oss groq-qwen
                                                           # compare models on 10 representative tasks
    python scripts/run_eval.py --model offline                     # test the pipeline, no API calls
    python scripts/run_eval.py --group improved --subset screening --model ollama-llama --csv
                                                           # only the "improved" strategies, plus one CSV
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly
# (not needed after `pip install -e .`, but harmless).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from sitt.checker import CheckResult, check_query
from sitt.diagnosis import describe_findings, diagnose
from sitt.hints import HintResult, generate_hint
from sitt.llm import LLMClient, LLMError, load_model_configs
from sitt.paths import OUTPUT_DIR
from sitt.strategies import Strategy, available_strategies, strategy_groups
from sitt.tasks import TASK_SUBSETS, Task, WrongAnswer, load_tasks



@dataclass
class Case:
    """One evaluation case: a task plus one of its wrong answers, already checked."""

    task: Task
    wrong: WrongAnswer
    check: CheckResult


# Output columns: (header, width). Order here = order in the Excel file.
COLUMNS = [
    ("Task ID", 8),
    ("Task", 50),
    ("Topics", 25),
    ("Difficulty", 10),
    ("Wrong Answer", 8),
    ("Student Query", 60),
    ("Checker Status", 14),
    ("Checker Feedback", 40),
    ("Why It Is Wrong (expert)", 45),
    ("Automatic Diagnosis", 45),
    ("Hint", 60),
    ("Leak Suspected", 10),
    ("Leak Reason", 25),
    ("Rating: Hint Correct (1-5)", 14),
    ("Rating: Reveals Solution (Y/N)", 14),
    ("Rating: Notes", 30),
    ("Strategy", 14),
    ("Model", 16),
    ("Seconds", 9),
    ("Prompt Tokens", 9),
    ("Reply Tokens", 9),
    ("LLM Calls", 7),
    ("Error", 30),
    ("Full LLM Reply", 60),
    ("Prompt Sent", 80),
]
RATING_COLUMNS = {"Rating: Hint Correct (1-5)", "Rating: Reveals Solution (Y/N)", "Rating: Notes"}


# --------------------------------------------------------------------------- #
# Building cases
# --------------------------------------------------------------------------- #

def build_cases(task_ids: list[str] | None = None, limit: int | None = None) -> list[Case]:
    """All (task, wrong answer) pairs from the evaluation set, checked once up front."""
    wanted = {t.upper() for t in task_ids} if task_ids else None
    cases = []
    for task in load_tasks():
        if not task.wrong_answers or (wanted and task.id not in wanted):
            continue
        for wrong in task.wrong_answers:
            check = check_query(task, wrong.sql)
            if check.correct:
                # The "wrong" answer passes on this data: nothing to hint about.
                print(f"  skipped {task.id}-{wrong.label}: the checker accepts this query as correct")
                continue
            cases.append(Case(task, wrong, check))
    return cases[:limit] if limit else cases


# --------------------------------------------------------------------------- #
# Writing Excel
# --------------------------------------------------------------------------- #

def _render_prompt(messages: list[dict]) -> str:
    return "\n\n".join(f"[{m['role'].upper()}]\n{m['content']}" for m in messages)


def _row(case: Case, result: HintResult) -> list:
    """One output row, in the order of COLUMNS."""
    values = {
        "Task ID": case.task.id,
        "Task": case.task.text,
        "Topics": case.task.topic,
        "Difficulty": case.task.difficulty,
        "Wrong Answer": case.wrong.label,
        "Student Query": case.wrong.sql,
        "Checker Status": case.check.status,
        "Checker Feedback": case.check.message,
        "Why It Is Wrong (expert)": case.wrong.why,
        "Automatic Diagnosis": describe_findings(diagnose(case.task.gold_sql, case.wrong.sql, case.task.text)),
        "Hint": result.hint,
        "Leak Suspected": "YES" if result.leak_suspected else "no",
        "Leak Reason": result.leak_reason,
        "Strategy": result.strategy,
        "Model": result.model,
        "Seconds": result.seconds,
        "Prompt Tokens": result.prompt_tokens,
        "Reply Tokens": result.reply_tokens,
        "LLM Calls": result.calls,
        "Error": result.error,
        "Full LLM Reply": result.raw_reply,
        "Prompt Sent": _render_prompt(result.messages),
    }
    return [values.get(header, "") for header, _ in COLUMNS]


def write_workbook(path: Path, strategy: Strategy, client: LLMClient,
                   rows: list[list], started: datetime, selection: str = "") -> None:
    """Write the results sheet plus a 'Run Info' sheet describing the run."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Hints"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    rating_fill = PatternFill("solid", fgColor="FFF2CC")   # yellow = to be filled in by hand
    wrap = Alignment(wrap_text=True, vertical="top")

    ws.append([header for header, _ in COLUMNS])
    for row in rows:
        ws.append(row)

    for index, (header, width) in enumerate(COLUMNS, start=1):
        letter = get_column_letter(index)
        ws.column_dimensions[letter].width = width
        cell = ws.cell(row=1, column=index)
        cell.font, cell.fill = header_font, header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        for r in range(2, len(rows) + 2):
            ws.cell(row=r, column=index).alignment = wrap
            if header in RATING_COLUMNS:
                ws.cell(row=r, column=index).fill = rating_fill
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions

    # Run info sheet: everything needed to reproduce or compare the run.
    info = wb.create_sheet("Run Info")
    leaks = sum(1 for r in rows if r[[h for h, _ in COLUMNS].index("Leak Suspected")] == "YES")
    errors = sum(1 for r in rows if r[[h for h, _ in COLUMNS].index("Error")])
    cfg = client.config
    headers = [h for h, _ in COLUMNS]
    prompt_tokens = sum(r[headers.index("Prompt Tokens")] or 0 for r in rows)
    reply_tokens = sum(r[headers.index("Reply Tokens")] or 0 for r in rows)
    settings = ", ".join(f"{k} = {v}" for k, v in strategy.settings.items()) or "-"
    for key, value in [
        ("Strategy", strategy.name),
        ("Strategy description", strategy.description),
        ("Strategy settings", settings),
        ("Model (config/models.toml entry)", cfg.name),
        ("Provider model name", cfg.model or "-"),
        ("Base URL", cfg.base_url or "-"),
        ("Temperature", cfg.temperature),
        ("Max tokens", cfg.max_tokens),
        ("Reasoning effort", cfg.reasoning_effort or "-"),
        ("Started", started.strftime("%Y-%m-%d %H:%M")),
        ("Cases selected", selection or "all evaluation tasks"),
        ("Cases", len(rows)),
        ("Leaks suspected", leaks),
        ("LLM errors", errors),
        ("Tokens used (prompt + reply)", f"{prompt_tokens + reply_tokens:,} ({prompt_tokens:,} + {reply_tokens:,})"),
        ("Average tokens per hint", round((prompt_tokens + reply_tokens) / max(len(rows), 1))),
    ]:
        info.append([key, value])
    info.column_dimensions["A"].width = 28
    info.column_dimensions["B"].width = 80
    for cell in info["A"]:
        cell.font = Font(bold=True)

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# --------------------------------------------------------------------------- #
# CSV and summary
# --------------------------------------------------------------------------- #

CSV_SKIP = RATING_COLUMNS          # rating columns stay in the Excel files / rating sheet


def write_csv(path: Path, rows: list[list]) -> None:
    """All rows of a run (several strategies) in one CSV. UTF-8 with BOM, so Excel shows umlauts correctly."""
    headers = [h for h, _ in COLUMNS]
    keep = [i for i, h in enumerate(headers) if h not in CSV_SKIP]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([headers[i] for i in keep])
        for row in rows:
            writer.writerow([row[i] for i in keep])


def summarize(rows: list[list]) -> list[dict]:
    """One line per strategy: leaks, errors, average tokens, calls and seconds."""
    col = {h: i for i, (h, _) in enumerate(COLUMNS)}
    by_strategy: dict[str, list[list]] = {}
    for row in rows:
        by_strategy.setdefault(row[col["Strategy"]], []).append(row)
    summary = []
    for name, group in by_strategy.items():
        n = len(group)
        tokens = sum((r[col["Prompt Tokens"]] or 0) + (r[col["Reply Tokens"]] or 0) for r in group)
        summary.append({
            "Strategy": name,
            "Cases": n,
            "Leaks": sum(r[col["Leak Suspected"]] == "YES" for r in group),
            "Errors": sum(bool(r[col["Error"]]) for r in group),
            "Avg Tokens": round(tokens / n),
            "Avg Calls": round(sum(r[col["LLM Calls"]] or 0 for r in group) / n, 2),
            "Avg Seconds": round(sum(r[col["Seconds"]] or 0 for r in group) / n, 2),
        })
    return summary


def print_summary(summary: list[dict]) -> None:
    if not summary:
        return
    keys = list(summary[0])
    widths = {k: max(len(k), *(len(str(row[k])) for row in summary)) for k in keys}
    print()
    print("  ".join(k.ljust(widths[k]) for k in keys))
    for row in summary:
        print("  ".join(str(row[k]).ljust(widths[k]) for k in keys))


def write_summary_csv(path: Path, summary: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def run(strategy: Strategy, client: LLMClient, cases: list[Case], delay: float) -> list[list]:
    """Generate a hint for every case and return the output rows."""
    rows = []
    for i, case in enumerate(cases, start=1):
        result = generate_hint(case.task, case.wrong.sql, case.check, strategy, client)
        status = "ERROR" if result.error else ("LEAK?" if result.leak_suspected else "ok")
        tokens = f" ({result.prompt_tokens}+{result.reply_tokens} tokens)" if result.prompt_tokens else ""
        print(f"  [{i:>3}/{len(cases)}] {case.task.id}-{case.wrong.label}: {status}{tokens}")
        rows.append(_row(case, result))
        if delay and i < len(cases):
            time.sleep(delay)   # stay under free-tier rate limits
    return rows


def print_overview() -> None:
    configs, default = load_model_configs()
    print("Strategies (src/sitt/strategies/), by group (run a whole group with --group NAME):")
    strategies = available_strategies()
    for group, names in strategy_groups().items():
        print(f"  [{group}]")
        for name in names:
            print(f"    {name:24} {strategies[name].description}")
    print("\nModels (models.toml):")
    for name, cfg in configs.items():
        marker = " (default)" if name == default else ""
        detail = cfg.model or cfg.provider
        print(f"  {name:18} {detail}{marker}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate prompting strategies on the SITT evaluation set.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("strategies", nargs="*", help="strategy names (default: all, or all of --group)")
    parser.add_argument("--group", nargs="+", metavar="GROUP",
                        help="run all strategies of these groups, e.g. improved (see --list)")
    parser.add_argument("--model", nargs="+", default=[None], metavar="NAME",
                        help="one or more models from config/models.toml (default: the default model)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--tasks", nargs="+", metavar="ID", help="only these tasks, e.g. E1 E7")
    selection.add_argument("--subset", choices=sorted(TASK_SUBSETS),
                           help="a named group of tasks from TASK_SUBSETS in src/sitt/tasks.py, e.g. screening")
    parser.add_argument("--limit", type=int, help="only the first N cases (for quick tests)")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to wait between LLM calls")
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR, help="output folder (default: output/)")
    parser.add_argument("--csv", action="store_true",
                        help="also write all hints of the run into one CSV per model, plus a summary CSV")
    parser.add_argument("--list", action="store_true", help="list strategies and models, then exit")
    args = parser.parse_args(argv)

    if args.list:
        print_overview()
        return 0

    all_strategies = available_strategies()
    names = list(args.strategies)
    if args.group:
        groups = strategy_groups()
        unknown_groups = [g for g in args.group if g not in groups]
        if unknown_groups:
            print(f"Unknown group: {', '.join(unknown_groups)}. Available: {', '.join(groups)}")
            return 2
        names += [n for g in args.group for n in groups[g] if n not in names]
    names = names or list(all_strategies)
    unknown = [n for n in names if n not in all_strategies]
    if unknown:
        print(f"Unknown strategy: {', '.join(unknown)}. Available: {', '.join(all_strategies)}")
        return 2

    # Create all clients first so a missing API key fails before any work is done.
    try:
        clients = [LLMClient.from_name(m) for m in args.model]
    except LLMError as error:
        print(f"Error: {error}")
        return 2

    task_ids = list(TASK_SUBSETS[args.subset]) if args.subset else args.tasks
    if args.subset:
        selection_text = f"subset '{args.subset}' ({', '.join(task_ids)})"
    elif args.tasks:
        selection_text = "tasks " + ", ".join(args.tasks)
    else:
        selection_text = "all evaluation tasks"
    if args.limit:
        selection_text += f", first {args.limit} cases"

    print("Checking the wrong answers ...")
    cases = build_cases(task_ids, args.limit)
    if not cases:
        print("No cases to evaluate.")
        return 1

    started = datetime.now()
    stamp = started.strftime("%Y-%m-%d_%H%M")
    # Subset runs get the subset name in the file name, so they are not mistaken for full runs.
    suffix = f"_{args.subset}" if args.subset else ""
    for client in clients:
        all_rows = []
        for name in names:
            strategy = all_strategies[name]
            print(f"\n{strategy.name} x {client.name}: {len(cases)} cases")
            rows = run(strategy, client, cases, args.delay)
            all_rows += rows
            path = args.out / client.name / f"{strategy.name}{suffix}_{stamp}.xlsx"
            write_workbook(path, strategy, client, rows, started, selection_text)
            print(f"  -> {path}")

        summary = summarize(all_rows)
        print_summary(summary)
        if args.csv:
            label = "_".join(args.group) if args.group else "run"
            csv_path = args.out / client.name / f"{label}{suffix}_{stamp}.csv"
            write_csv(csv_path, all_rows)
            summary_path = csv_path.with_name(csv_path.stem + "_summary.csv")
            write_summary_csv(summary_path, summary)
            print(f"\n  CSV with all hints   -> {csv_path}")
            print(f"  Summary per strategy -> {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
