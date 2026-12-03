"""Which typical student mistakes does the code diagnosis explain well?

Applies typical mistakes (missing quotes, missing comma, missing GROUP BY, ...) to the reference
solution of every task, runs the checker and the diagnosis on the result, and reports per mistake:

    specific   the diagnosis explains it (a rule, e.g. "Sales has no quotes ...")
    vague      only a clause difference ("one condition is different ...")
    nothing    no finding at all
    marked     the wrong part can be marked ① in the editor

Vague and nothing are where the LLM has to guess, and guesses produce wrong hints.

    python scripts/mistake_audit.py            # summary per mistake
    python scripts/mistake_audit.py --details  # every case
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sitt.checker import check_query  # noqa: E402
from sitt.diagnosis import diagnose, locate  # noqa: E402
from sitt.tasks import load_tasks  # noqa: E402

VAGUE = re.compile(r"is different from what the task needs|is missing an? (item|condition|alternative)|"
                   r"has an? (item|condition) that the task does not need|does not need, or that is wrong|"
                   r"clause that the task does not need|is missing a \w+( \w+)? clause|built quite differently|"
                   r"is missing somewhere", re.I)


def _sub_once(pattern, repl, sql, flags=re.I):
    new = re.sub(pattern, repl, sql, count=1, flags=flags)
    return new if new != sql else None


def _drop_group_by(sql):
    return _sub_once(r"\s+GROUP\s+BY\s+[\w., ]+?(?=\s+HAVING|\s+ORDER|\s*\)|\s*;|\s*$)", "", sql)


def _misspell_column(sql):
    m = re.search(r"SELECT\s+(?:DISTINCT\s+)?(?:\w+\.)?([a-z_]{5,})", sql, re.I)
    if not m:
        return None
    word = m.group(1)
    return sql[:m.start(1)] + word[:2] + word[3:] + sql[m.end(1):]


def _drop_join_condition(sql):
    new = _sub_once(r"\s+ON\s+[\w.]+\s*=\s*[\w.]+(\s+AND\s+[\w.]+\s*=\s*[\w.]+)*", "", sql)
    return new.replace(" JOIN ", " CROSS JOIN ") if new else None


def _remove_or_parens(sql):
    return _sub_once(r"\(\s*([^()]*?\bOR\b[^()]*?)\s*\)", r"\1", sql)


def _between_to_strict(sql):
    return _sub_once(r"([\w.]+)\s+BETWEEN\s+(\S+)\s+AND\s+(\S+)", r"\1 > \2 AND \1 < \3", sql)


MUTATIONS = {
    "text value without quotes":   lambda s: _sub_once(r"=\s*'([A-Za-z]\w*)'", r"= \1", s),
    "double quotes for text":      lambda s: _sub_once(r"=\s*'([^']+)'", r'= "\1"', s),
    "wrong upper/lower case":      lambda s: _sub_once(r"=\s*'([A-Z][a-z]+)'", lambda m: f"= '{m.group(1).lower()}'", s),
    "misspelled column":           _misspell_column,
    "missing comma in SELECT":     lambda s: _sub_once(r"^(\s*SELECT\s+(?:DISTINCT\s+)?[\w.]+)\s*,", r"\1", s),
    "comma before FROM":           lambda s: _sub_once(r"\s+FROM\b", ", FROM", s),
    "keyword typo (SELEC)":        lambda s: _sub_once(r"^\s*SELECT\b", "SELEC", s),
    "missing GROUP BY":            _drop_group_by,
    "HAVING written as WHERE":     lambda s: _sub_once(r"\bHAVING\b", "WHERE", s) if not re.search(r"\bWHERE\b", s, re.I) else None,
    "IS NULL written as = NULL":   lambda s: _sub_once(r"\bIS\s+NULL\b", "= NULL", s),
    "missing DISTINCT":            lambda s: _sub_once(r"\bSELECT\s+DISTINCT\b", "SELECT", s),
    "COUNT(DISTINCT x) as COUNT(x)": lambda s: _sub_once(r"COUNT\s*\(\s*DISTINCT\s+", "COUNT(", s),
    "missing join condition":      _drop_join_condition,
    "LEFT JOIN as JOIN":           lambda s: _sub_once(r"\bLEFT\s+(OUTER\s+)?JOIN\b", "JOIN", s),
    "OR without parentheses":      _remove_or_parens,
    "IN (subquery) as = (subquery)": lambda s: _sub_once(r"\bIN\s*\(\s*SELECT\b", "= (SELECT", s),
    "NOT EXISTS as EXISTS":        lambda s: _sub_once(r"\bNOT\s+EXISTS\b", "EXISTS", s),
    ">= written as >":             lambda s: _sub_once(r">=", ">", s),
    "BETWEEN as > and <":          _between_to_strict,
    "DESC missing in ORDER BY":    lambda s: _sub_once(r"(\bORDER\s+BY\b[^;]*?)\s+DESC\b", r"\1", s),
    "missing ORDER BY":            lambda s: _sub_once(r"\s+ORDER\s+BY\s+[^;]*?(?=\s+LIMIT|\s*;|\s*$)", "", s),
    "SUM instead of COUNT":        lambda s: _sub_once(r"\bCOUNT\s*\(\s*\*\s*\)", "SUM(1.0)", s),
    "AVG instead of SUM":          lambda s: _sub_once(r"\bSUM\s*\(", "AVG(", s),
    "missing WHERE condition":     lambda s: _sub_once(r"\s+AND\s+[\w.]+\s*(=|<|>|<=|>=|<>)\s*'?[\w.-]+'?(?=\s|;|$|\))", "", s),
}


def classify(task, sql):
    check = check_query(task, sql)
    if check.correct:
        return "accepted", check, []
    findings = diagnose(task.gold_sql, sql, task.text)
    if not findings:
        return "nothing", check, findings
    first = findings[0]
    return ("vague" if VAGUE.search(first.message) else "specific"), check, findings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--details", action="store_true", help="list every case")
    args = parser.parse_args()

    stats = defaultdict(lambda: defaultdict(int))
    examples = defaultdict(list)
    for task in load_tasks():
        for name, mutate in MUTATIONS.items():
            try:
                sql = mutate(task.gold_sql)
            except Exception:
                sql = None
            if not sql or sql == task.gold_sql:
                continue
            verdict, check, findings = classify(task, sql)
            stats[name][verdict] += 1
            if verdict not in ("accepted",) and findings and locate(sql, findings):
                stats[name]["marked"] += 1
            if check.status == "error" and re.search(r"near \"[^\"]*\": syntax|syntax error|incomplete input|unrecognized token", check.message):
                stats[name]["cryptic error"] += 1
            examples[name].append((task.id, verdict, check.message[:90], findings[0].message[:110] if findings else ""))

    cols = ["specific", "vague", "nothing", "accepted", "marked", "cryptic error"]
    print(f"{'mistake':32}" + "".join(f"{c:>15}" for c in cols))
    for name in MUTATIONS:
        if name in stats:
            print(f"{name:32}" + "".join(f"{stats[name][c]:>15}" for c in cols))
    print("\naccepted = the checker accepts the changed query on this data (not a mistake here).")
    if args.details:
        for name in MUTATIONS:
            print(f"\n## {name}")
            for tid, verdict, msg, finding in examples[name]:
                print(f"  {tid:4} {verdict:9} check: {msg}\n       finding: {finding}")


if __name__ == "__main__":
    main()
