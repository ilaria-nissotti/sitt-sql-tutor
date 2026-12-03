"""Rate hints from several models in one blind sheet, then summarise the ratings.

Step 1 - create a rating sheet from the evaluation results:

    python scripts/rating.py create

    Collects the newest results file per model and strategy (default: the
    "screening" subset runs) and writes ONE Excel file:

        output/rating/rating_screening_<YYYY-MM-DD>_<HHMM>.xlsx

    All hints for the same wrong query are grouped together. Within each group
    the models are shown as A, B, C, ... in random order, so you rate without
    knowing which model wrote which hint. Fill in the yellow columns.

Step 2 - summarise once you've rated (fully or partly):

    python scripts/rating.py summarize                 # newest rating sheet
    python scripts/rating.py summarize output/rating/rating_screening_....xlsx

    Reveals which model was which and writes a comparison table to
    output/rating/<same name>_summary.xlsx (your rating file is not changed).

Adding a model later (e.g. after tomorrow's run) without rating twice:

    python scripts/rating.py create --keep-ratings output/rating/rating_screening_....xlsx

    Ratings you already gave are copied into the new sheet; only the new
    model's hints are left to rate.

Options for create:  --subset NAME (default: screening; "all" = full runs)
                     --models A B ...   --strategies X Y ...   --seed N
"""

from __future__ import annotations

import argparse
import random
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import Workbook, load_workbook  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation  # noqa: E402

from sitt.paths import OUTPUT_DIR  # noqa: E402

RATING_DIR = OUTPUT_DIR / "rating"

# Results file names look like: <strategy>[_<subset>]_<YYYY-MM-DD>_<HHMM>.xlsx
_RESULT_NAME = re.compile(r"^(?P<rest>.+)_(?P<stamp>\d{4}-\d{2}-\d{2}_\d{4})\.xlsx$")

# Columns of the rating sheet: (header, width). Yellow = filled in by the rater.
SHEET_COLUMNS = [
    ("Hint ID", 8),
    ("Task ID", 8),
    ("Wrong Answer", 8),
    ("Strategy", 14),
    ("Model", 7),                       # blind label A, B, C, ...
    ("Task", 45),
    ("Student Query", 50),
    ("Why It Is Wrong (expert)", 45),
    ("Hint", 70),
    ("Hint Correct (1-5)", 11),
    ("Reveals Solution (Y/N)", 11),
    ("Notes", 30),
    ("Auto Leak Check", 10),
]
RATING_HEADERS = ("Hint Correct (1-5)", "Reveals Solution (Y/N)", "Notes")

# Hidden sheet that maps each Hint ID back to its model (used by `summarize`).
KEY_COLUMNS = ["Hint ID", "Model", "Strategy", "Task ID", "Wrong Answer", "Source File",
               "Seconds", "Prompt Tokens", "Reply Tokens", "Error"]


# --------------------------------------------------------------------------- #
# Reading results files
# --------------------------------------------------------------------------- #

def _read_rows(path: Path, sheet: str) -> list[dict]:
    """All rows of a sheet as dicts keyed by header."""
    wb = load_workbook(path, read_only=True, data_only=True)
    rows = list(wb[sheet].iter_rows(values_only=True))
    wb.close()
    if not rows:
        return []
    header = [str(h) if h is not None else "" for h in rows[0]]
    return [dict(zip(header, r)) for r in rows[1:] if any(v is not None for v in r)]


def find_result_files(subset: str, models: list[str] | None,
                      strategies: list[str] | None) -> dict[tuple[str, str], Path]:
    """Newest results file per (model, strategy). subset="all" means full runs (no subset in the name)."""
    return {key: paths[0] for key, paths in find_all_result_files(subset, models, strategies).items()}


def find_all_result_files(subset: str, models: list[str] | None,
                          strategies: list[str] | None) -> dict[tuple[str, str], list[Path]]:
    """All results files per (model, strategy), newest first (repeated runs, e.g. for consistency)."""
    runs: dict[tuple[str, str], list[tuple[str, Path]]] = defaultdict(list)
    for model_dir in sorted(p for p in OUTPUT_DIR.iterdir() if p.is_dir() and p.name not in ("rating", "judge")):
        model = model_dir.name
        if model == "offline" or (models and model not in models):
            continue
        for path in model_dir.glob("*.xlsx"):
            match = _RESULT_NAME.match(path.name)
            if not match or path.name.startswith("~$"):
                continue
            rest = match.group("rest")
            if subset == "all":
                if any(rest.endswith(f"_{s}") for s in _known_subsets()):
                    continue
                strategy = rest
            else:
                if not rest.endswith(f"_{subset}"):
                    continue
                strategy = rest[: -len(subset) - 1]
            if strategies and strategy not in strategies:
                continue
            runs[(model, strategy)].append((match.group("stamp"), path))
    return {key: [path for _, path in sorted(found, reverse=True)] for key, found in sorted(runs.items())}


def _known_subsets() -> list[str]:
    from sitt.tasks import TASK_SUBSETS
    return list(TASK_SUBSETS)


def _case_order(task_id: str) -> tuple:
    """Sort E2 before E10."""
    match = re.match(r"([A-Z]+)(\d+)", task_id or "")
    return (match.group(1), int(match.group(2))) if match else (task_id, 0)


# --------------------------------------------------------------------------- #
# create
# --------------------------------------------------------------------------- #

def load_previous_ratings(path: Path) -> dict[tuple, dict]:
    """Ratings from an earlier rating sheet, keyed by (model, strategy, task, wrong answer)."""
    key_rows = {r["Hint ID"]: r for r in _read_rows(path, "Key")}
    ratings = {}
    for row in _read_rows(path, "Rate"):
        key = key_rows.get(row.get("Hint ID"))
        if key and any(row.get(h) not in (None, "") for h in RATING_HEADERS):
            ratings[(key["Model"], key["Strategy"], key["Task ID"], key["Wrong Answer"])] = \
                {h: row.get(h) for h in RATING_HEADERS}
    return ratings


def create(subset: str, models: list[str] | None, strategies: list[str] | None,
           keep_ratings: Path | None, seed: int | None, out_dir: Path = RATING_DIR) -> Path | None:
    files = find_result_files(subset, models, strategies)
    if not files:
        print(f"No results found for subset '{subset}' in {OUTPUT_DIR}. Run scripts/run_eval.py first.")
        return None

    print("Using these results files:")
    for (model, strategy), path in files.items():
        print(f"  {model:20} {strategy:18} {path.name}")

    # Group hints by case: (task, wrong answer, strategy) -> [(model, row, file)]
    groups: dict[tuple, list] = defaultdict(list)
    for (model, strategy), path in files.items():
        for row in _read_rows(path, "Hints"):
            groups[(row["Task ID"], row["Wrong Answer"], strategy)].append((model, row, path))

    previous = load_previous_ratings(keep_ratings) if keep_ratings else {}
    rng = random.Random(seed)

    wb = Workbook()
    ws = wb.active
    ws.title = "Rate"
    ws.append([h for h, _ in SHEET_COLUMNS])
    key_ws = wb.create_sheet("Key")
    key_ws.append(KEY_COLUMNS)

    yellow = PatternFill("solid", fgColor="FFF2CC")
    group_fills = [PatternFill("solid", fgColor="FFFFFF"), PatternFill("solid", fgColor="EEF2FA")]
    wrap = Alignment(wrap_text=True, vertical="top")
    headers = [h for h, _ in SHEET_COLUMNS]
    hint_no, copied = 0, 0

    ordered = sorted(groups.items(), key=lambda kv: (kv[0][2], _case_order(kv[0][0]), kv[0][1]))
    for group_index, ((task_id, wrong, strategy), entries) in enumerate(ordered):
        rng.shuffle(entries)                                   # blind: random model order per case
        for label_index, (model, row, path) in enumerate(entries):
            hint_no += 1
            hint_id = f"H{hint_no:04d}"
            old = previous.get((model, strategy, task_id, wrong), {})
            copied += bool(old)
            hint_text = row.get("Hint") or (f"[no hint - error: {row.get('Error')}]" if row.get("Error") else "[empty]")
            values = {
                "Hint ID": hint_id, "Task ID": task_id, "Wrong Answer": wrong, "Strategy": strategy,
                "Model": chr(ord("A") + label_index),
                "Task": row.get("Task"), "Student Query": row.get("Student Query"),
                "Why It Is Wrong (expert)": row.get("Why It Is Wrong (expert)"),
                "Hint": hint_text,
                "Hint Correct (1-5)": old.get("Hint Correct (1-5)"),
                "Reveals Solution (Y/N)": old.get("Reveals Solution (Y/N)"),
                "Notes": old.get("Notes"),
                "Auto Leak Check": row.get("Leak Suspected"),
            }
            ws.append([values[h] for h in headers])
            key_ws.append([hint_id, model, strategy, task_id, wrong, str(path.relative_to(OUTPUT_DIR)),
                           row.get("Seconds"), row.get("Prompt Tokens"), row.get("Reply Tokens"), row.get("Error")])
            r = ws.max_row
            for c, header in enumerate(headers, start=1):
                cell = ws.cell(row=r, column=c)
                cell.alignment = wrap
                cell.fill = yellow if header in RATING_HEADERS else group_fills[group_index % 2]

    # Formatting: header, widths, frozen panes, filters, dropdowns.
    for c, (header, width) in enumerate(SHEET_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(c)].width = width
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="305496")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = ws.dimensions
    last = ws.max_row
    score_col = get_column_letter(headers.index("Hint Correct (1-5)") + 1)
    leak_col = get_column_letter(headers.index("Reveals Solution (Y/N)") + 1)
    score_dv = DataValidation(type="whole", operator="between", formula1="1", formula2="5",
                              showErrorMessage=True, error="Enter a whole number from 1 to 5.")
    leak_dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(score_dv)
    ws.add_data_validation(leak_dv)
    score_dv.add(f"{score_col}2:{score_col}{last}")
    leak_dv.add(f"{leak_col}2:{leak_col}{last}")
    key_ws.sheet_state = "hidden"   # don't peek: it says which model wrote each hint

    # Short instructions on a separate sheet.
    guide = wb.create_sheet("How to rate", 0)
    for line in [
        "How to rate",
        "",
        "Go to the 'Rate' sheet. Each block of rows (same background colour) is ONE wrong query;",
        "the rows in it are hints from different models, labelled A, B, C... in random order.",
        "",
        "Hint Correct (1-5): compare the hint with 'Why It Is Wrong (expert)'",
        "   5 = names exactly the expert's mistake, fully",
        "   4 = right mistake, but incomplete",
        "   3 = vague, but points in the right direction",
        "   2 = mostly off / talks about something that isn't the problem",
        "   1 = wrong or misleading",
        "",
        "Reveals Solution (Y/N): Y if the hint gives away the fix (SQL, the exact condition or clause,",
        "   'use X instead of Y'). Saying WHERE the problem is does not count as revealing.",
        "   You only need to type Y: an empty cell counts as N once the hint has a score.",
        "",
        "Quick mode: filter Strategy = zero_shot first, and use only 5 / 3 / 1",
        "   (found the mistake / partly / wrong). Run `summarize` after 10-15 blocks to see the trend.",
        "",
        "Notes: anything worth remembering (tone, too long, confusing, ...).",
        "",
        "'Auto Leak Check' = the automatic check (only catches complete working queries).",
        "",
        "When done (or partly done), save and run:  python scripts/rating.py summarize",
    ]:
        guide.append([line])
    guide["A1"].font = Font(bold=True, size=14)
    guide.column_dimensions["A"].width = 100
    wb.active = wb.sheetnames.index("Rate")

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"rating_{subset}_{datetime.now():%Y-%m-%d_%H%M}.xlsx"
    wb.save(path)
    print(f"\n{hint_no} hints in {len(groups)} groups ({len({m for m, _ in files})} models).")
    if keep_ratings:
        print(f"Copied {copied} existing ratings from {keep_ratings.name}.")
    print(f"Rating sheet: {path}")
    return path


# --------------------------------------------------------------------------- #
# summarize
# --------------------------------------------------------------------------- #

def _score(value) -> int | None:
    try:
        score = int(float(value))
    except (TypeError, ValueError):
        return None
    return score if 1 <= score <= 5 else None


def _yes_no(value) -> bool | None:
    text = str(value or "").strip().upper()
    return True if text.startswith("Y") else False if text.startswith("N") else None


def _stats(items: list[dict]) -> dict:
    scores = [i["score"] for i in items if i["score"] is not None]
    leaks = [i["leak"] for i in items if i["leak"] is not None]
    return {
        "hints": len(items),
        "rated": len(scores),
        "avg": round(statistics.mean(scores), 2) if scores else None,
        "good": f"{sum(s >= 4 for s in scores) / len(scores):.0%}" if scores else None,
        "bad": f"{sum(s <= 2 for s in scores) / len(scores):.0%}" if scores else None,
        "leak": f"{sum(leaks) / len(leaks):.0%}" if leaks else None,
        "errors": sum(1 for i in items if i["error"]),
        "seconds": round(statistics.mean(i["seconds"] for i in items if i["seconds"] is not None), 1)
        if any(i["seconds"] is not None for i in items) else None,
        "tokens": round(statistics.mean(i["tokens"] for i in items if i["tokens"]), 0)
        if any(i["tokens"] for i in items) else None,
    }


def summarize(path: Path | None) -> Path | None:
    if path is None:
        candidates = sorted((p for p in RATING_DIR.glob("rating_*.xlsx")
                             if not p.stem.endswith("_summary") and not p.name.startswith("~$")),
                            key=lambda p: p.stat().st_mtime)
        if not candidates:
            print(f"No rating sheet found in {RATING_DIR}. Run `python scripts/rating.py create` first.")
            return None
        path = candidates[-1]
    print(f"Reading ratings from {path}")

    key_rows = {r["Hint ID"]: r for r in _read_rows(path, "Key")}
    items = []
    for row in _read_rows(path, "Rate"):
        key = key_rows.get(row.get("Hint ID"))
        if not key:
            continue
        score = _score(row.get("Hint Correct (1-5)"))
        leak = _yes_no(row.get("Reveals Solution (Y/N)"))
        if leak is None and score is not None:
            leak = False        # rated hint with an empty Reveals cell counts as "no" (only Y needs typing)
        items.append({
            "model": key["Model"], "strategy": key["Strategy"],
            "score": score,
            "leak": leak,
            "error": key.get("Error"),
            "seconds": key.get("Seconds"),
            "tokens": (key.get("Prompt Tokens") or 0) + (key.get("Reply Tokens") or 0),
        })

    by_model: dict[str, list] = defaultdict(list)
    by_model_strategy: dict[tuple, list] = defaultdict(list)
    for item in items:
        by_model[item["model"]].append(item)
        by_model_strategy[(item["model"], item["strategy"])].append(item)

    model_stats = {m: _stats(v) for m, v in by_model.items()}
    ranking = sorted(model_stats.items(), key=lambda kv: (kv[1]["avg"] is None, -(kv[1]["avg"] or 0)))

    columns = [("Model", 20), ("Hints", 7), ("Rated", 7), ("Avg correctness (1-5)", 12),
               ("Good hints (4-5)", 10), ("Poor hints (1-2)", 10), ("Reveals solution", 10),
               ("Errors", 7), ("Avg seconds", 9), ("Avg tokens", 9)]

    def as_row(name, s):
        return [name, s["hints"], s["rated"], s["avg"], s["good"], s["bad"], s["leak"],
                s["errors"], s["seconds"], s["tokens"]]

    wb = Workbook()
    ws = wb.active
    ws.title = "By model"
    ws.append([c for c, _ in columns])
    for model, s in ranking:
        ws.append(as_row(model, s))

    ws2 = wb.create_sheet("By model and strategy")
    ws2.append(["Strategy"] + [c for c, _ in columns])
    for (model, strategy), group in sorted(by_model_strategy.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        ws2.append([strategy] + as_row(model, _stats(group)))

    for sheet, offset in ((ws, 0), (ws2, 1)):
        widths = ([14] if offset else []) + [w for _, w in columns]
        for c, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(c)].width = width
            cell = sheet.cell(row=1, column=c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="305496")
            cell.alignment = Alignment(wrap_text=True, vertical="center")

    out = path.with_name(f"{path.stem}_summary.xlsx")
    wb.save(out)

    # Print the ranking to the terminal too.
    print(f"\n{'Model':20} {'rated':>7} {'avg':>5} {'good':>6} {'poor':>6} {'reveals':>8} {'errors':>7} {'sec':>5}")
    for model, s in ranking:
        print(f"{model:20} {s['rated']:>3}/{s['hints']:<3} {s['avg'] if s['avg'] is not None else '-':>5} "
              f"{s['good'] or '-':>6} {s['bad'] or '-':>6} {s['leak'] or '-':>8} {s['errors']:>7} "
              f"{s['seconds'] if s['seconds'] is not None else '-':>5}")
    unrated = sum(1 for i in items if i["score"] is None)
    if unrated:
        print(f"\nNote: {unrated} of {len(items)} hints are not rated yet; the numbers only use rated hints.")
    print(f"\nSummary saved to {out}")
    return out


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Blind rating of hints across models.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    make = commands.add_parser("create", help="create a blind rating sheet from results files")
    make.add_argument("--subset", default="screening",
                      help='which runs to use: a subset name (default: screening) or "all" for full runs')
    make.add_argument("--models", nargs="+", metavar="NAME", help="only these models (default: all found)")
    make.add_argument("--strategies", nargs="+", metavar="NAME", help="only these strategies (default: all found)")
    make.add_argument("--keep-ratings", type=Path, metavar="FILE",
                      help="copy ratings from an earlier rating sheet into the new one")
    make.add_argument("--seed", type=int, help="random seed for the blind order (for reproducibility)")

    summary = commands.add_parser("summarize", help="summarise a filled-in rating sheet")
    summary.add_argument("file", nargs="?", type=Path, help="rating sheet (default: the newest one)")

    args = parser.parse_args(argv)
    if args.command == "create":
        return 0 if create(args.subset, args.models, args.strategies, args.keep_ratings, args.seed) else 1
    return 0 if summarize(args.file) else 1


if __name__ == "__main__":
    sys.exit(main())
