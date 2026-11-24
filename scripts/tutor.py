"""SITT in the terminal: pick a task, write a query, get it checked, ask for hints.

Examples:
    python scripts/tutor.py                       # choose a task from the list
    python scripts/tutor.py P5                    # start with task P5
    python scripts/tutor.py E7 --strategy socratic --model groq-gpt-oss

While solving a task, type your SQL and finish it with a line that ends in ";".
Commands:
    :hint      get a (further) hint for your last attempt
    :schema    show the tables and columns
    :task      show the task again
    :next      go to the next task
    :list      choose another task
    :quit      exit
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make the `sitt` package in src/ importable when this script is run directly
# (not needed after `pip install -e .`, but harmless).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sitt.checker import CheckResult, check_query
from sitt.database import table_columns
from sitt.hints import generate_hint
from sitt.llm import LLMClient, LLMError
from sitt.strategies import available_strategies, get_strategy
from sitt.tasks import Task, get_task, load_tasks

MAX_HINTS = 4
SHOWN_ROWS = 10


def print_task_list() -> None:
    current = None
    for task in load_tasks():
        if task.source != current:
            current = task.source
            print("\nPractice tasks (SwissData database)" if current == "practice"
                  else "\nExam-style tasks (Fund Manager Awards database)")
        print(f"  {task.id:4} [difficulty {task.difficulty}]  {task.text[:75]}")


def print_schema(task: Task) -> None:
    for table, columns in table_columns(task.db_id).items():
        print(f"  {table}({', '.join(columns)})")


def print_result(result: CheckResult) -> None:
    if result.columns:
        print("  " + " | ".join(result.columns))
        for row in result.rows[:SHOWN_ROWS]:
            print("  " + " | ".join("NULL" if v is None else str(v) for v in row))
        if result.got_count and result.got_count > SHOWN_ROWS:
            print(f"  ... ({result.got_count} rows)")
    mark = "OK " if result.correct else "X  "
    print(f"\n{mark}{result.message}")


def read_sql() -> str:
    """Read lines until one ends with ';' or a ':command' is entered."""
    lines: list[str] = []
    while True:
        try:
            line = input("sql> " if not lines else "...> ")
        except EOFError:
            return ":quit"
        if not lines and line.strip().startswith(":"):
            return line.strip().lower()
        lines.append(line)
        if line.rstrip().endswith(";"):
            return "\n".join(lines).strip().rstrip(";")


def solve(task: Task, strategy, client: LLMClient | None) -> str:
    """Work on one task. Returns the command that ended it (:next, :list, :quit)."""
    print(f"\n=== {task.id} ({task.topic}, difficulty {task.difficulty}) ===\n{task.text}")
    print("Type :schema to see the tables, :hint for a hint, :quit to exit.\n")
    last_sql, last_check, hints = "", None, []

    while True:
        entry = read_sql()
        if entry in (":quit", ":q", ":next", ":list"):
            return entry
        if entry == ":schema":
            print_schema(task)
        elif entry == ":task":
            print(task.text)
        elif entry == ":hint":
            if last_check is None or last_check.correct:
                print("Write a query first, then ask for a hint." if last_check is None else "Already solved!")
            elif client is None:
                print("No LLM available (see the error at start-up).")
            elif len(hints) >= MAX_HINTS:
                print(f"You've used all {MAX_HINTS} hints for this task. Try again or look at :schema.")
            else:
                result = generate_hint(task, last_sql, last_check, strategy, client, tuple(hints))
                if result.error:
                    print(f"Could not get a hint: {result.error}")
                else:
                    hints.append(result.hint)
                    print(f"\nHint {len(hints)}/{MAX_HINTS}: {result.hint}\n")
        elif entry.startswith(":"):
            print("Unknown command. Commands: :hint :schema :task :next :list :quit")
        else:
            last_sql, last_check = entry, check_query(task, entry)
            print_result(last_check)
            if last_check.correct:
                print(f"\nReference solution, for comparison:\n{task.gold_sql}\n\n(:next for the next task)")
            else:
                print("Type :hint for a hint, or try again.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SITT terminal tutor",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("task", nargs="?", help="task id to start with, e.g. P5")
    parser.add_argument("--strategy", default="chain_of_thought", choices=list(available_strategies()),
                        help="prompting strategy for hints (default: chain_of_thought)")
    parser.add_argument("--model", help="model from config/models.toml (default: the default model)")
    args = parser.parse_args(argv)

    strategy = get_strategy(args.strategy)
    try:
        client = LLMClient.from_name(args.model)
    except LLMError as error:
        print(f"Note: hints are disabled. {error}")
        client = None

    tasks = list(load_tasks())
    task_id = args.task
    while True:
        if task_id is None:
            print_task_list()
            task_id = input("\nTask id (or :quit): ").strip()
            if task_id.lower() in (":quit", ":q", ""):
                return 0
        try:
            task = get_task(task_id)
        except KeyError as error:
            print(error)
            task_id = None
            continue

        command = solve(task, strategy, client)
        if command in (":quit", ":q"):
            return 0
        if command == ":next":
            index = tasks.index(task)
            task_id = tasks[(index + 1) % len(tasks)].id
        else:
            task_id = None


if __name__ == "__main__":
    sys.exit(main())
