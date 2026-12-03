"""Run a query clause by clause, in the order the database evaluates it.

Used by the "Step through your query" screen and the "How your query runs"
cards on the Practice screen. Supports one SELECT block:

    SELECT ... FROM ... [WHERE ...] [GROUP BY ...] [HAVING ...] [ORDER BY ...]

FROM may list tables with commas or use JOIN ... ON. Subqueries inside
conditions are fine; UNION, WITH and subqueries in FROM are not supported.
No LLM is involved: every number comes from running SQL on a sandboxed copy
of the practice database (sitt.database.new_database). Only the first
MAX_SHOWN rows of each step are kept for display; counts are always exact.
"""

import re
import sqlite3

from sitt.database import friendly_error, new_database

MAX_SHOWN = 50      # rows kept per step for display
MAX_GROUPS = 12     # groups kept for display
MAX_GROUP_ROWS = 6  # rows kept per group for display

CLAUSE_RE = re.compile(
    r"\b(select|from|where|group\s+by|having|order\s+by|limit|union|intersect|except|with)\b",
    re.IGNORECASE,
)
JOIN_RE = re.compile(
    r"\b(?:natural\s+)?(?:(?:left|right|full)\s+(?:outer\s+)?|inner\s+|cross\s+)?join\b",
    re.IGNORECASE,
)
AGG_RE = re.compile(r"\b(count|sum|avg|min|max|group_concat)\s*\(", re.IGNORECASE)
NOT_ALIAS = {"on", "where", "join", "left", "right", "full", "inner", "cross", "natural", "using"}


class Unsupported(Exception):
    """The query has a shape the step-through does not handle."""


def _top_level(sql):
    """Yield (index, char) for characters outside quotes and parentheses."""
    depth, quote = 0, None
    for i, ch in enumerate(sql):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0:
            yield i, ch


def _strip_comments(sql):
    sql = re.sub(r"--[^\n]*", lambda m: " " * len(m.group()), sql)
    return re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group()), sql, flags=re.S)


def split_clauses(sql):
    """Return {clause: (text, start, end)} for each top-level clause."""
    clean = _strip_comments(sql)
    top = {i for i, _ in _top_level(clean)}
    marks = [m for m in CLAUSE_RE.finditer(clean) if m.start() in top]
    if marks and marks[0].group(1).lower() == "with":
        raise Unsupported("The step-through does not support WITH (CTEs) yet.")
    if not marks or marks[0].group(1).lower() != "select":
        raise Unsupported("The step-through needs a query that starts with SELECT.")
    clauses = {}
    for n, m in enumerate(marks):
        key = re.sub(r"\s+", " ", m.group(1).lower())
        if key in ("union", "intersect", "except", "with"):
            raise Unsupported(f"The step-through does not support {key.upper()} yet.")
        if key in clauses:
            raise Unsupported("The step-through handles one SELECT block at a time.")
        end = marks[n + 1].start() if n + 1 < len(marks) else len(clean)
        text = clean[m.end():end].strip().rstrip(";").strip()
        clauses[key] = (text, m.start(), end)
    if "from" not in clauses:
        raise Unsupported("The step-through needs a FROM clause.")
    return clauses


def _split_top(text, pattern):
    """Split text on a regex, but only where the match is at top level."""
    top = {i for i, _ in _top_level(text)}
    parts, last = [], 0
    for m in re.finditer(pattern, text, re.IGNORECASE):
        if m.start() in top:
            parts.append(text[last:m.start()])
            last = m.end()
    parts.append(text[last:])
    return [p.strip() for p in parts if p.strip()]


def _tables(from_text):
    """Return [(table, alias)] for each table in a FROM clause."""
    pieces = []
    for part in _split_top(from_text, r","):
        pieces += _split_top(part, JOIN_RE.pattern)
    tables = []
    for piece in pieces:
        piece = re.split(r"\b(?:on|using)\b", piece, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        if piece.startswith("("):
            raise Unsupported("The step-through does not support subqueries in FROM yet.")
        words = [w for w in piece.split() if w.lower() != "as"]
        if not words:
            continue
        alias = words[1] if len(words) > 1 and words[1].lower() not in NOT_ALIAS else words[0]
        tables.append((words[0], alias))
    return tables


def _aggregates(text):
    """Return the aggregate calls in text, e.g. ['count(*)', 'sum(credits)']."""
    found = []
    for m in AGG_RE.finditer(text):
        depth, i = 0, m.end() - 1
        while i < len(text):
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            if depth == 0:
                break
            i += 1
        call = text[m.start():i + 1]
        if call not in found:
            found.append(call)
    return found


def _conjuncts(where):
    if re.search(r"\bbetween\b", where, re.IGNORECASE):
        return [where]
    return _split_top(where, r"\band\b")


def _lines(sql, start, end):
    """1-based line numbers covered by sql[start:end]."""
    first = sql.count("\n", 0, start) + 1
    last = first + sql[start:end].rstrip().count("\n")
    return list(range(first, last + 1))


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def step_through(sql: str, db_id: str, setup_sql: str | None = None) -> dict:
    """Evaluate a query step by step on a fresh copy of database `db_id`.

    Returns {"steps": [...], "line_order": {line: step index}, "error": None},
    or {"steps": [], "line_order": {}, "error": "message for the student"}.
    Each step has: key, title, clause, gets, does, passes, headline, short,
    count, kind ("rows" | "groups" | "result"), columns, rows or groups,
    total (exact number of rows or groups), summary, lines.
    """
    try:
        clauses = split_clauses(sql)
        conn = new_database(db_id, setup_sql=setup_sql)
        try:
            return _run_steps(conn, sql, clauses)
        finally:
            conn.close()
    except Unsupported as error:
        return {"steps": [], "line_order": {}, "error": str(error)}
    except (sqlite3.Error, sqlite3.Warning) as error:
        return {"steps": [], "line_order": {}, "error": friendly_error(error)}


def _run_steps(conn, sql, clauses):
    q = lambda s: conn.execute(s).fetchall()
    count = lambda s: conn.execute(f"select count(*) from ({s})").fetchone()[0]
    from_text = clauses["from"][0]
    where = clauses.get("where", ("",))[0]
    group = clauses.get("group by", ("",))[0]
    having = clauses.get("having", ("",))[0]
    select_text = clauses["select"][0]

    tables = _tables(from_text)
    cols, labels = [], []
    for table, alias in tables:
        try:
            names = [d[0] for d in conn.execute(f'select * from "{table}" limit 0').description]
        except sqlite3.Error:
            raise Unsupported(f"There is no table called {table}.") from None
        prefix = f"{alias}." if len(tables) > 1 or alias != table else ""
        for name in names:
            cols.append(f'{alias}."{name}"')
            labels.append(f"{prefix}{name}")
    col_sql = ", ".join(cols)
    sizes = {t: q(f'select count(*) from "{t}"')[0][0] for t, _ in tables}
    base = f"select {col_sql} from {from_text}"
    steps = []

    # Step 1: FROM --------------------------------------------------------------
    n_from = count(base)
    joined = bool(JOIN_RE.search(from_text))
    if len(tables) == 1:
        does, headline = f"Reads every row of {tables[0][0]}. No row is checked yet.", _plural(n_from, "row")
    elif joined:
        does, headline = "Joins the tables. Only pairs that meet the ON condition are passed on.", _plural(n_from, "row")
    else:
        does = (f"Combines every {tables[0][0]} row with every {tables[1][0]} row"
                + (" and so on" if len(tables) > 2 else "") + ". No row is checked yet.")
        headline = " × ".join(str(sizes[t]) for t, _ in tables) + f" = {_plural(n_from, 'row')}"
    steps.append({
        "key": "FROM", "title": "Combine the tables" if len(tables) > 1 else "Read the table",
        "clause": " × ".join(t for t, _ in tables) if len(tables) > 1 else tables[0][0],
        "gets": " and ".join(f"{t} ({_plural(sizes[t], 'row')})" for t, _ in tables),
        "does": does, "passes": _plural(n_from, "row"), "headline": headline, "short": does,
        "count": _plural(n_from, "row"), "kind": "rows", "columns": labels, "total": n_from,
        "rows": [(r, "Passed on", True) for r in q(f"{base} limit {MAX_SHOWN}")],
        "status_header": "After FROM", "summary": _plural(n_from, "row"),
        "lines": _lines(sql, *clauses["from"][1:]),
    })

    # Step 2: WHERE (shown even without a condition: then nothing is removed) ----
    if where:
        parts = _conjuncts(where)
        tests = ", ".join(f"case when ({c}) then 1 else 0 end" for c in parts)
        rows = []
        for r in q(f"select {col_sql}, {tests} from {from_text} limit {MAX_SHOWN}"):
            data, flags = r[:len(cols)], r[len(cols):]
            failed = [c for c, ok in zip(parts, flags) if not ok]
            rows.append((data, "Kept" if not failed else f"Removed · {failed[0]} is not true", not failed))
        kept = count(f"{base} where {where}")
        steps.append({
            "key": "WHERE", "title": "Check each row on its own", "clause": where,
            "gets": f"The {_plural(n_from, 'row')} from FROM",
            "does": "Keeps a row only if " + " and ".join(parts) + ".",
            "passes": _plural(kept, "row"), "headline": f"{_plural(kept, 'row')} stay",
            "short": f"{n_from - kept} of {_plural(n_from, 'row')} are removed.",
            "count": _plural(kept, "row"), "kind": "rows", "columns": labels, "rows": rows, "total": n_from,
            "status_header": "After WHERE", "summary": f"{kept} of {_plural(n_from, 'row')} kept",
            "lines": _lines(sql, *clauses["where"][1:]),
        })
        where_sql = f" where {where}"
    else:
        kept = n_from
        steps.append({
            "key": "WHERE", "title": "Check each row on its own", "clause": "no condition",
            "gets": f"The {_plural(n_from, 'row')} from FROM", "does": "There is no WHERE, so every row stays.",
            "passes": _plural(kept, "row"), "headline": f"{_plural(kept, 'row')} stay",
            "short": ("Nothing removes the combinations that do not belong together."
                      if len(tables) > 1 and not joined else "Nothing is removed."),
            "count": _plural(kept, "row"), "kind": "rows", "columns": labels, "total": n_from,
            "rows": [(r, "Kept · no condition", True) for r in q(f"{base} limit {MAX_SHOWN}")],
            "status_header": "After WHERE", "summary": f"{kept} of {_plural(n_from, 'row')} kept",
            "lines": [],
        })
        where_sql = ""

    # Steps 3 and 4: GROUP BY and HAVING -----------------------------------------
    if group:
        gexprs = _split_top(group, r",")
        gsel = ", ".join(gexprs)
        aggs = _aggregates(select_text + " " + having)
        grouped = f"from {from_text}{where_sql} group by {group}"
        n_groups = count(f"select 1 {grouped}")
        agg_sql = (", " + ", ".join(aggs)) if aggs else ""
        member_where = where_sql + (" and " if where_sql else " where ") + " and ".join(f"({e}) is ?" for e in gexprs)
        groups = []
        for r in q(f"select {gsel}{agg_sql} {grouped} limit {MAX_GROUPS}"):
            key, agg_vals = tuple(r[:len(gexprs)]), r[len(gexprs):]
            members = conn.execute(f"{base}{member_where} limit {MAX_GROUP_ROWS}", key).fetchall()
            size = conn.execute(f"select count(*) from {from_text}{member_where}", key).fetchone()[0]
            groups.append({"key": key, "label": ", ".join(f"{e} = {v}" for e, v in zip(gexprs, key)),
                           "rows": members, "size": size, "aggs": list(zip(aggs, agg_vals)),
                           "status": None, "ok": True})
        steps.append({
            "key": "GROUP BY", "title": "Sort the rows into groups", "clause": group,
            "gets": f"The {_plural(kept, 'row')} that passed WHERE",
            "does": f"Puts all rows with the same {group} into one group.",
            "passes": _plural(n_groups, "group"), "headline": _plural(n_groups, "group"),
            "short": f"Rows with the same {group} form one group.", "count": _plural(n_groups, "group"),
            "kind": "groups", "columns": labels, "groups": groups, "total": n_groups,
            "summary": f"{_plural(kept, 'row')} in {_plural(n_groups, 'group')}",
            "lines": _lines(sql, *clauses["group by"][1:]),
        })
        if having:
            verdict = {tuple(r[:-1]): bool(r[-1]) for r in q(
                f"select {gsel}, case when ({having}) then 1 else 0 end {grouped}")}
            hgroups = [dict(g, ok=verdict.get(g["key"], False),
                            status="Kept" if verdict.get(g["key"]) else f"Removed · {having} is not true")
                       for g in groups]
            n_ok = sum(verdict.values())
            steps.append({
                "key": "HAVING", "title": "Check each group as a whole", "clause": having,
                "gets": f"The {_plural(n_groups, 'group')} from GROUP BY",
                "does": f"Keeps a group only if {having}.", "passes": _plural(n_ok, "group"),
                "headline": _plural(n_ok, "group"),
                "short": f"{n_groups - n_ok} of {_plural(n_groups, 'group')} are removed.",
                "count": _plural(n_ok, "group"), "kind": "groups", "columns": labels, "groups": hgroups,
                "total": n_groups, "summary": f"{n_ok} of {_plural(n_groups, 'group')} kept",
                "lines": _lines(sql, *clauses["having"][1:]),
            })

    # Last step: SELECT (with DISTINCT / ORDER BY / LIMIT) ---------------------------
    final = sql.strip().rstrip(";")
    cursor = conn.execute(final)
    out_cols = [d[0] for d in cursor.description]
    out_rows = cursor.fetchmany(MAX_SHOWN)
    n_out = count(final)
    extras = []
    if re.match(r"\s*distinct\b", select_text, re.IGNORECASE):
        extras.append("DISTINCT then removes duplicate rows.")
    if "order by" in clauses:
        extras.append(f"ORDER BY sorts the result by {clauses['order by'][0]}.")
    per = "one row per group" if group else "one row per remaining row"
    if not group and _aggregates(select_text):
        per = "one row for all remaining rows together"
    shape = f"{_plural(n_out, 'row')}, {_plural(len(out_cols), 'column')}"
    steps.append({
        "key": "SELECT", "title": "Write the output", "clause": select_text,
        "gets": f"What {steps[-1]['key']} passed on",
        "does": f"Writes {per}: {select_text}. " + " ".join(extras),
        "passes": shape, "headline": shape, "short": "Only the requested columns are kept.",
        "count": _plural(n_out, "row"), "kind": "result", "columns": out_cols, "total": n_out,
        "rows": [(r, "", True) for r in out_rows], "summary": shape,
        "lines": _lines(sql, *clauses["select"][1:]) + (
            _lines(sql, *clauses["order by"][1:]) if "order by" in clauses else []),
    })

    line_order = {}
    for i, step in enumerate(steps):
        for line in step["lines"]:
            line_order.setdefault(line, i)
    return {"steps": steps, "line_order": line_order, "error": None}

