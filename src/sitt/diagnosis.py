"""Find the mistake in a student's query with code, before any LLM is involved.

Small LLMs are bad at *finding* a bug by comparing two queries, but good at
*rewording* a known diagnosis into a friendly hint. This module does the
finding part deterministically:

1. Rules for well-known SQL mistakes (aggregate in WHERE, integer division,
   LIMIT that cuts off ties, COUNT without DISTINCT, ...).
2. A clause-by-clause comparison of the student's query with the reference
   solution: which clause differs, which conditions are missing or extra.

    from sitt.diagnosis import diagnose, describe_findings
    findings = diagnose(task.gold_sql, student_sql, task_text=task.text)
    print(describe_findings(findings))                         # incl. reference snippets
    print(describe_findings(findings, show_reference=False))   # safe for a prompt without the solution

The comparison is purely textual. It works best when the student's query is
close to the reference; when the approach is completely different (e.g.
INTERSECT instead of EXISTS) it says so instead of listing dozens of differences.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Top-level clause keywords, longest first so "GROUP BY" wins over "GROUP".
CLAUSES = ("WITH", "SELECT", "FROM", "WHERE", "GROUP BY", "HAVING", "ORDER BY", "LIMIT", "OFFSET",
           "UNION ALL", "UNION", "INTERSECT", "EXCEPT", "UPDATE", "SET", "DELETE FROM", "INSERT INTO",
           "VALUES")
SET_OPERATORS = {"UNION ALL", "UNION", "INTERSECT", "EXCEPT"}
_CLAUSE_RE = re.compile(r"\b(" + "|".join(c.replace(" ", r"\s+") for c in CLAUSES) + r")\b", re.I)
_JOIN_RE = re.compile(r"\b((?:NATURAL\s+)?(?:LEFT|RIGHT|FULL|INNER|CROSS)?\s*(?:OUTER\s+)?JOIN)\b", re.I)
_AGGREGATES = r"(?:COUNT|SUM|AVG|MIN|MAX|TOTAL|GROUP_CONCAT)"
_SQL_WORDS = {
    "select", "from", "where", "and", "or", "not", "in", "exists", "is", "null", "as", "on", "join",
    "left", "right", "inner", "outer", "group", "by", "having", "order", "limit", "offset", "distinct",
    "count", "sum", "avg", "min", "max", "case", "when", "then", "else", "end", "desc", "asc", "like",
    "between", "round", "cast", "real", "integer", "set", "update", "delete", "insert", "into", "values",
    "with", "union", "all", "intersect", "except",
}

# How many clause differences still count as "close to the reference".
MAX_DIFFERENCES = 4


@dataclass(frozen=True)
class Finding:
    """One thing that is wrong (or different) in the student's query."""

    clause: str                 # e.g. "WHERE", "JOIN Ceremony", "statement", "approach"
    message: str                # what is wrong, in words (never contains reference SQL)
    concept: str = ""           # the SQL concept behind it, e.g. "integer division"
    student: str = ""           # the student's SQL fragment, if any
    reference: str = ""         # the reference SQL fragment, if any (confidential)


# --------------------------------------------------------------------------- #
# Splitting SQL into parts
# --------------------------------------------------------------------------- #

def _strip_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)


def _top_level_spans(sql: str) -> list[bool]:
    """For each character: is it at parenthesis depth 0 and outside a string literal?"""
    flags, depth, quote = [], 0, None
    for ch in sql:
        if quote:
            flags.append(False)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            flags.append(False)
        elif ch == "(":
            depth += 1
            flags.append(False)
        elif ch == ")":
            depth = max(depth - 1, 0)
            flags.append(False)
        else:
            flags.append(depth == 0)
    return flags


def _top_level_matches(pattern: re.Pattern, sql: str) -> list[re.Match]:
    top = _top_level_spans(sql)
    return [m for m in pattern.finditer(sql) if top[m.start()]]


def split_clauses(sql: str) -> list[tuple[str, str]]:
    """[(CLAUSE, text), ...] for the top level of a statement, e.g. [("SELECT", "a.MName"), ("FROM", ...)].

    Subqueries stay inside the clause they belong to.
    """
    sql = _strip_comments(sql).strip().rstrip(";")
    matches = _top_level_matches(_CLAUSE_RE, sql)
    parts = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(sql)
        name = re.sub(r"\s+", " ", m.group(1).upper())
        parts.append((name, sql[m.end():end].strip()))
    return parts


def split_top_level(text: str, separator: str) -> list[str]:
    """Split on a separator (',' or 'AND') only at the top level."""
    pattern = re.compile(r"," if separator == "," else r"\b" + separator + r"\b", re.I)
    pieces, last = [], 0
    for m in _top_level_matches(pattern, text):
        # "BETWEEN x AND y" is one condition, not two.
        if separator.upper() == "AND" and re.search(r"\bBETWEEN\s+\S+\s*$", text[last:m.start()], re.I):
            continue
        pieces.append(text[last:m.start()])
        last = m.end()
    pieces.append(text[last:])
    return [p.strip() for p in pieces if p.strip()]


def split_joins(from_text: str) -> list[tuple[str, str, str]]:
    """[(join type, table, ON condition), ...] for a FROM clause. The first table has join type ''."""
    matches = _top_level_matches(_JOIN_RE, from_text)
    chunks, starts = [], [0] + [m.end() for m in matches]
    kinds = [""] + [re.sub(r"\s+", " ", m.group(1).upper()).strip() for m in matches]
    ends = [m.start() for m in matches] + [len(from_text)]
    for kind, start, end in zip(kinds, starts, ends):
        chunk = from_text[start:end].strip()
        on = re.split(r"\bON\b", chunk, maxsplit=1, flags=re.I)
        table = on[0].split()[0] if on[0].split() else ""
        chunks.append((kind, table, on[1].strip() if len(on) > 1 else ""))
    return chunks


def norm(sql: str) -> str:
    """Lowercase, single spaces, no spaces next to brackets/operators: for comparing fragments."""
    sql = re.sub(r"\s+", " ", sql.strip().lower())
    sql = re.sub(r"\s*([(),=<>!*/+-])\s*", r"\1", sql)
    return sql


def identifiers(sql: str) -> list[str]:
    """Column/table names in a fragment (no keywords, numbers or string literals), in order, unique."""
    sql = re.sub(r"'[^']*'", " ", sql)
    seen = []
    for word in re.findall(r"[A-Za-z_][\w.]*", sql):
        if word.lower() not in _SQL_WORDS and word not in seen:
            seen.append(word)
    return seen


def _without_subqueries(text: str) -> str:
    """The text with every parenthesised SELECT removed (so rules only look at this query level)."""
    out, depth, start = [], 0, None
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            if depth == 0 and re.match(r"\(\s*SELECT\b", text[i:], re.I):
                start = i
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and start is not None:
                start = None
                i += 1
                continue
        if start is None:
            out.append(ch)
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------- #
# Rules for typical mistakes
# --------------------------------------------------------------------------- #

def _clause(parts: list[tuple[str, str]], name: str) -> str:
    return next((text for clause, text in parts if clause == name), "")


def _rule_findings(gold: str, student: str, task_text: str) -> list[Finding]:
    s_parts, g_parts = split_clauses(student), split_clauses(gold)
    s_all, g_all = _strip_comments(student), _strip_comments(gold)
    found = []

    s_kind = s_parts[0][0] if s_parts else ""
    g_kind = g_parts[0][0] if g_parts else ""
    if {s_kind, g_kind} & {"UPDATE", "DELETE FROM", "INSERT INTO"} and s_kind != g_kind:
        found.append(Finding("statement", f"The student uses a {s_kind.split()[0]} statement, but the task "
                             f"needs a different kind of statement.", "choosing the right DML statement",
                             student=s_kind, reference=g_kind))

    where = _without_subqueries(_clause(s_parts, "WHERE"))
    agg = re.search(_AGGREGATES + r"\s*\(", where, re.I)
    if agg:
        found.append(Finding("WHERE", "An aggregate function is used in the WHERE clause. WHERE filters single "
                             "rows before groups exist, so aggregates cannot be used there.",
                             "WHERE vs. HAVING", student=where.strip()))

    if re.search(_AGGREGATES + r"\s*\(\s*" + _AGGREGATES + r"\s*\(", s_all, re.I):
        found.append(Finding("SELECT", "One aggregate function is nested directly inside another; SQL does not "
                             "allow that in one query level (it needs a subquery or CTE first).",
                             "nested aggregates"))

    decimal = r"\d+\.\d+|\bCAST\s*\(|\bREAL\b"
    if "/" in _without_subqueries(s_all) and not re.search(decimal, s_all, re.I) and re.search(decimal, g_all, re.I):
        found.append(Finding("SELECT", "The student divides one whole number by another. In SQLite that is "
                             "integer division: the decimals are cut off before anything else happens.",
                             "integer division"))

    s_limit = _clause(s_parts, "LIMIT")
    if s_limit and not _clause(g_parts, "LIMIT") and re.search(r"\btie|\bties\b|same number", task_text, re.I):
        found.append(Finding("LIMIT", "LIMIT returns a fixed number of rows, so rows that tie with the last "
                             "one are cut off, although the task wants all tied rows.",
                             "LIMIT and ties", student=f"LIMIT {s_limit}"))

    s_count = re.findall(r"COUNT\s*\(\s*(?!DISTINCT)(?!\*)([\w.]+)\s*\)", s_all, re.I)
    g_distinct = re.findall(r"COUNT\s*\(\s*DISTINCT\s+([\w.]+)\s*\)", g_all, re.I)
    if s_count and any(c.lower() in {d.lower() for d in g_distinct} for c in s_count):
        found.append(Finding("COUNT", "COUNT counts every row, including repeated values; the task needs each "
                             "value counted only once.", "COUNT vs. COUNT(DISTINCT ...)",
                             student=f"COUNT({s_count[0]})"))

    if re.search(r"=\s*NULL\b|<>\s*NULL\b|!=\s*NULL\b", _clause(s_parts, "WHERE"), re.I):
        found.append(Finding("WHERE", "A comparison with NULL using = or <> is never true.", "testing for NULL"))

    # Same column compared with two different values, joined by AND: no single row can match.
    for cond_group in [split_top_level(_without_subqueries(where), "AND")]:
        values: dict[str, set[str]] = {}
        for cond in cond_group:
            m = re.fullmatch(r"\s*([\w.]+)\s*=\s*('[^']*')\s*", cond)
            if m:
                values.setdefault(m.group(1).lower(), set()).add(m.group(2))
        for column, vals in values.items():
            if len(vals) > 1:
                found.append(Finding("WHERE", f"The WHERE clause requires {column} to have two different values "
                                     f"in the same row at once, which no row can satisfy.",
                                     "conditions on one row vs. on several rows",
                                     student=" AND ".join(c for c in cond_group if column in c.lower())))

    # OR between values of one column when the task asks for both: returns rows with either value.
    ors = re.findall(r"([\w.]+)\s*=\s*'[^']*'\s+OR\s+\1\s*=\s*'[^']*'", where, re.I)
    if ors and re.search(r"\bAND\b|\bboth\b", task_text):
        found.append(Finding("WHERE", f"OR on {ors[0]} keeps rows that match either value, but the task asks "
                             f"for results that satisfy both.", "OR vs. requiring both (across several rows)"))

    found += _compare_filters(g_all, s_all)
    return found


_COMPARISON = re.compile(r"([A-Za-z_][\w.]*)\s*(<>|!=|>=|<=|=|>|<)\s*('[^']*'|\d+(?:\.\d+)?)")


def _filters(sql: str) -> dict[tuple[str, str], str]:
    """{(column without alias, value): operator} for every `column op literal` anywhere in the query."""
    found = {}
    for column, op, value in _COMPARISON.findall(sql):
        found[(column.split(".")[-1].lower(), value.lower())] = "<>" if op == "!=" else op
    return found


def _compare_filters(gold: str, student: str) -> list[Finding]:
    """Simple filters (column vs. fixed value) anywhere in the query: missing ones and changed operators.

    Works even when the two queries are structured completely differently.
    """
    g, s = _filters(gold), _filters(student)
    found = []
    for (column, value), op in g.items():
        if (column, value) not in s:
            # e.g. the student wrote CYear in a different form: only report filters on literal values
            # that the student never compares at all.
            if not any(c == column and v == value for c, v in s):
                found.append(Finding("filter", f"A filter on {column} (comparing it with {value}) that the task "
                                     f"needs is missing somewhere in the student's query.", "filtering the right rows",
                                     reference=f"{column} {op} {value}"))
        elif s[(column, value)] != op:
            found.append(Finding("filter", f"The comparison on {column} uses a different operator than the task "
                                 f"needs (check the boundary value {value} and whether it should be included).",
                                 "comparison operators and boundaries",
                                 student=f"{column} {s[(column, value)]} {value}",
                                 reference=f"{column} {op} {value}"))
    return found


# --------------------------------------------------------------------------- #
# Clause-by-clause comparison
# --------------------------------------------------------------------------- #

def _compare_lists(clause: str, student: list[str], reference: list[str], what: str) -> list[Finding]:
    s_norm, g_norm = {norm(x): x for x in student}, {norm(x): x for x in reference}
    only_s = [s_norm[k] for k in s_norm if k not in g_norm]
    only_g = [g_norm[k] for k in g_norm if k not in s_norm]
    found = []
    a = "an" if what[0] in "aeiou" else "a"
    if only_s and only_g and len(only_s) == len(only_g) == 1:
        found.append(Finding(clause, f"One {what} in the {clause} clause is different from what the task needs "
                             f"(involving {', '.join(identifiers(only_g[0])) or 'other values'}).",
                             student=only_s[0], reference=only_g[0]))
        return found
    for item in only_s:
        found.append(Finding(clause, f"The {clause} clause has {a} {what} that the task does not need, or that is "
                             f"wrong.", student=item))
    for item in only_g:
        found.append(Finding(clause, f"The {clause} clause is missing {a} {what} (involving "
                             f"{', '.join(identifiers(item)) or 'other values'}).", reference=item))
    return found


def _compare_from(student: str, reference: str) -> list[Finding]:
    s_joins, g_joins = split_joins(student), split_joins(reference)
    s_tables = {t.lower(): (k, t, on) for k, t, on in s_joins}
    g_tables = {t.lower(): (k, t, on) for k, t, on in g_joins}
    found = []
    for key, (kind, table, on) in s_tables.items():
        if key not in g_tables:
            found.append(Finding(f"JOIN {table}", f"The student's query joins table {table}, which the reference "
                                 f"does not join at this level (joining can drop or duplicate rows).",
                                 student=f"{kind} {table} ON {on}".strip()))
            continue
        g_kind, _, g_on = g_tables[key]
        if (kind or "JOIN").replace("INNER ", "") != (g_kind or "JOIN").replace("INNER ", "") and kind and g_kind:
            found.append(Finding(f"JOIN {table}", f"The type of join for table {table} is different from what "
                                 f"the task needs.", "join types (inner vs. outer)", student=kind, reference=g_kind))
        found += _compare_lists(f"JOIN {table} ON", split_top_level(on, "AND"), split_top_level(g_on, "AND"),
                                "join condition")
    for key, (kind, table, on) in g_tables.items():
        if key not in s_tables:
            found.append(Finding(f"JOIN {table}", f"The student's query does not use table {table}, which the "
                                 f"task needs.", reference=f"{kind} {table} ON {on}".strip()))
    return found


def _compare_clauses(gold: str, student: str) -> list[Finding]:
    s_parts, g_parts = split_clauses(student), split_clauses(gold)
    s_names = [c for c, _ in s_parts]
    g_names = [c for c, _ in g_parts]
    s_dict, g_dict = dict(s_parts), dict(g_parts)

    if set(s_names) & SET_OPERATORS or set(g_names) & SET_OPERATORS or ("WITH" in s_names) != ("WITH" in g_names):
        return [Finding("approach", "The student's query uses a different overall approach than the reference "
                        "(e.g. a set operation or a subquery/CTE structure); compare what each part returns "
                        "instead of comparing clause by clause.")]

    found = []
    for name in dict.fromkeys(g_names + s_names):      # keep order, no duplicates
        s_text, g_text = s_dict.get(name), g_dict.get(name)
        if s_text is not None and g_text is not None and norm(s_text) == norm(g_text):
            continue
        if name in ("UPDATE", "DELETE FROM", "INSERT INTO"):
            continue    # statement type is handled by the rules
        if g_text is None:
            found.append(Finding(name, f"The student's query has a {name} clause that the task does not need.",
                                 student=f"{name} {s_text}"))
        elif s_text is None:
            found.append(Finding(name, f"The student's query is missing a {name} clause "
                                 f"(involving {', '.join(identifiers(g_text)) or 'values'}).",
                                 reference=f"{name} {g_text}"))
        elif name in ("WHERE", "HAVING"):
            found += _compare_lists(name, split_top_level(s_text, "AND"), split_top_level(g_text, "AND"),
                                    "condition")
        elif name in ("SELECT", "GROUP BY", "ORDER BY", "SET"):
            strip_alias = (lambda x: re.sub(r"\s+AS\s+\w+$", "", x, flags=re.I)) if name == "SELECT" else (lambda x: x)
            found += _compare_lists(name, [strip_alias(x) for x in split_top_level(s_text, ",")],
                                    [strip_alias(x) for x in split_top_level(g_text, ",")], "item")
        elif name == "FROM":
            found += _compare_from(s_text, g_text)
        else:
            found.append(Finding(name, f"The {name} clause is different from what the task needs.",
                                 student=s_text, reference=g_text))

    if len(found) > MAX_DIFFERENCES:
        return [Finding("approach", "The student's query is built quite differently from the reference "
                        f"({len(found)} differences); focus on the overall logic first.")]
    return found


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def diagnose(gold_sql: str, student_sql: str, task_text: str = "") -> list[Finding]:
    """All findings for a student's query: known mistake patterns first, then clause differences."""
    rules = _rule_findings(gold_sql, student_sql, task_text)
    clauses = _compare_clauses(gold_sql, student_sql)
    # A rule already explains a clause: drop the plain difference for that clause, keep the rule.
    explained = {f.clause for f in rules}
    clauses = [f for f in clauses if f.clause not in explained or f.clause == "approach"]
    # Filter findings repeat what a clause difference already says when the queries are close.
    if not any(f.clause == "approach" for f in clauses):
        covered = " ".join(norm(f.student + " " + f.reference) for f in clauses)
        rules = [f for f in rules if f.clause != "filter" or norm(f.reference).split()[0] not in covered
                 or f.student]
    return rules + clauses


def describe_findings(findings: list[Finding], show_reference: bool = True) -> str:
    """The findings as a bullet list for a prompt.

    show_reference=False leaves out the reference SQL fragments (only names the
    columns involved), so it can go into a prompt that must not see the solution.
    """
    if not findings:
        return "- No difference found automatically; look at the checker's row comparison."
    lines = []
    for f in findings:
        line = f"- [{f.clause}] {f.message}"
        if f.concept:
            line += f" Concept: {f.concept}."
        if f.student:
            line += f"\n    student's part: {re.sub(chr(10), ' ', f.student).strip()}"
        if show_reference and f.reference:
            line += f"\n    reference part: {re.sub(chr(10), ' ', f.reference).strip()}"
        lines.append(line)
    return "\n".join(lines)


def reference_fragments(findings: list[Finding]) -> list[str]:
    """Normalised reference snippets from the findings: a hint that contains one gives the fix away."""
    frags = []
    for f in findings:
        if f.reference and f.clause not in ("statement",):
            frags += [norm(p) for p in split_top_level(f.reference, "AND")]
    return [f for f in frags if len(f) >= 8]
