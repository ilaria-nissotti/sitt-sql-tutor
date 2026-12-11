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
from dataclasses import dataclass, replace

from sitt.concepts import detect_in_sql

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
    concept_id: str = ""        # id from data/concepts.json, e.g. "HAVING"; links the mistake to a slide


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
    """The text with every parenthesized SELECT removed (so rules only look at this query level)."""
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
                             f"needs a different kind of statement.", "choosing the right DML statement", concept_id="DML",
                             student=s_kind, reference=g_kind))

    where = _without_subqueries(_clause(s_parts, "WHERE"))
    agg = re.search(_AGGREGATES + r"\s*\(", where, re.I)
    if agg:
        found.append(Finding("WHERE", "An aggregate function is used in the WHERE clause. WHERE filters single "
                             "rows before groups exist, so aggregates cannot be used there.",
                             "WHERE vs. HAVING", student=where.strip(), concept_id="HAVING"))

    if re.search(_AGGREGATES + r"\s*\(\s*" + _AGGREGATES + r"\s*\(", s_all, re.I):
        found.append(Finding("SELECT", "One aggregate function is nested directly inside another; SQL does not "
                             "allow that in one query level (it needs a subquery or CTE first).",
                             "nested aggregates", concept_id="SUBQUERY"))

    decimal = r"\d+\.\d+|\bCAST\s*\(|\bREAL\b"
    if "/" in _without_subqueries(s_all) and not re.search(decimal, s_all, re.I) and re.search(decimal, g_all, re.I):
        found.append(Finding("SELECT", "The student divides one whole number by another. In SQLite that is "
                             "integer division: the decimals are cut off before anything else happens.",
                             "integer division", concept_id="INTEGER_DIVISION"))

    s_limit = _clause(s_parts, "LIMIT")
    if s_limit and not _clause(g_parts, "LIMIT") and re.search(r"\btie|\bties\b|same number", task_text, re.I):
        found.append(Finding("LIMIT", "LIMIT returns a fixed number of rows, so rows that tie with the last "
                             "one are cut off, although the task wants all tied rows.",
                             "LIMIT and ties", student=f"LIMIT {s_limit}", concept_id="LIMIT"))

    s_count = re.findall(r"COUNT\s*\(\s*(?!DISTINCT)(?!\*)([\w.]+)\s*\)", s_all, re.I)
    g_distinct = re.findall(r"COUNT\s*\(\s*DISTINCT\s+([\w.]+)\s*\)", g_all, re.I)
    if s_count and any(c.lower() in {d.lower() for d in g_distinct} for c in s_count):
        found.append(Finding("COUNT", "COUNT counts every row, including repeated values; the task needs each "
                             "value counted only once.", "COUNT vs. COUNT(DISTINCT ...)",
                             student=f"COUNT({s_count[0]})", concept_id="COUNT_DISTINCT"))

    # The task wants each value once (SELECT DISTINCT), the student lists one row per source row.
    g_select, s_select = _clause(g_parts, "SELECT"), _clause(s_parts, "SELECT")
    if (re.match(r"\s*DISTINCT\b", g_select, re.I) and s_select and not re.match(r"\s*DISTINCT\b", s_select, re.I)
            and not _clause(s_parts, "GROUP BY")):
        found.append(Finding("SELECT", "The query returns one row per row of the table, so the same value appears "
                             "several times, but the task asks for each value only once.",
                             "removing duplicate rows", student=s_select.strip(), concept_id="DISTINCT"))

    # A text value without quotes (department = Sales) is read as a column name.
    for m in re.finditer(r"([\w.]+)\s*(?:=|<>|!=|<=|>=|<|>)\s*([A-Za-z_]\w*)\b(?!\s*[.(])", s_all):
        word = m.group(2)
        if word.upper() in {"NULL", "TRUE", "FALSE", "ALL", "ANY", "SOME", "SELECT"}:
            continue
        if re.search(r"'" + re.escape(word) + r"'", g_all, re.I) and not re.search(
                r"(?<!')\b" + re.escape(word) + r"\b(?!')", re.sub(r"'[^']*'", "''", g_all), re.I):
            found.append(Finding("WHERE", f"In {m.group(0)}, {word} has no quotes, so SQL reads it as the name of "
                                 f"a column, and there is no such column. A text value has to be written in "
                                 f"single quotes.", "text values need quotes", student=m.group(0),
                                 concept_id="WHERE_FILTER"))
            break

    # = with a wildcard: = compares exactly, % and _ only work with LIKE.
    eq_wild = re.search(r"([\w.]+)\s*(?:=|<>|!=)\s*'([^']*[%_][^']*)'", s_all)
    if eq_wild and re.search(r"\bLIKE\b", g_all, re.I):
        found.append(Finding("WHERE", f"In {eq_wild.group(0)}, = compares exactly: it looks for values that really "
                             f"are '{eq_wild.group(2)}', with the % as a normal character. % and _ only work "
                             f"as wildcards with a different comparison.", "LIKE patterns with % and _",
                             student=eq_wild.group(0), concept_id="LIKE_PATTERN"))

    # 'null' in quotes is the four-letter text, not a missing value.
    text_null = re.search(r"([\w.]+)\s*(?:=|<>|!=)\s*'null'", s_all, re.I)
    if text_null:
        found.append(Finding("WHERE", f"{text_null.group(0)} compares {text_null.group(1)} with the text 'null' "
                             f"(the four letters), not with a missing value. A missing value (NULL) is not text, "
                             f"so this condition never finds it.", "testing for NULL",
                             student=text_null.group(0), concept_id="NULL_HANDLING"))

    eq_null = re.search(r"[\w.]+\s*(?:=|<>|!=)\s*NULL\b", _clause(s_parts, "WHERE"), re.I)
    if eq_null:
        found.append(Finding("WHERE", "A comparison with NULL using = or <> is never true.", "testing for NULL",
                             student=eq_null.group(0), concept_id="NULL_HANDLING"))

    # LIKE without % or _ only matches the exact text, but the task needs a pattern.
    plain_like = re.search(r"([\w.]+)\s+LIKE\s+'([^'%_]*)'", s_all, re.I)
    if plain_like and re.search(r"\bLIKE\s+'[^']*[%_][^']*'", g_all, re.I):
        found.append(Finding("WHERE", f"LIKE '{plain_like.group(2)}' has no wildcard (% or _), so it only matches "
                             f"values that are exactly '{plain_like.group(2)}', not values that contain it.",
                             "LIKE patterns with % and _", student=plain_like.group(0), concept_id="LIKE_PATTERN"))

    # A column compared with itself ("WHERE MID = MID") is true for every row, so it selects nothing particular.
    itself = re.search(r"(?<![\w.])([A-Za-z_][\w.]*)\s*=\s*\1(?![\w.])", s_all, re.I)
    if itself:
        effect = {"UPDATE": "the UPDATE changes every row of the table",
                  "DELETE FROM": "the DELETE removes every row of the table"}.get(s_kind, "it does not filter out any row")
        clause = next((c for c, text in s_parts if itself.group(0) in text), "WHERE")
        found.append(Finding(clause, f"The condition {itself.group(0)} compares {itself.group(1)} with itself. "
                             f"That is true for every row (unless the value is NULL), so {effect}. To pick particular "
                             f"rows, the column has to be compared with a value or with a column of another table.",
                             "a condition that is always true", student=itself.group(0), concept_id="WHERE_FILTER"))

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
    found += _more_rules(gold, student, s_parts, g_parts, s_all, g_all)
    return found


# Words that start or structure a query; a near miss of one of these is a typo ("SELEC").
_KEYWORDS = ("SELECT", "FROM", "WHERE", "GROUP", "ORDER", "HAVING", "JOIN", "DISTINCT", "BETWEEN", "EXISTS",
             "UNION", "LIMIT", "COUNT", "UPDATE", "DELETE", "INSERT", "VALUES", "RECURSIVE", "INTERSECT", "EXCEPT")
_AGG_MEANING = {"SUM": "adds the values up (a total)", "AVG": "computes the average", "COUNT": "counts rows",
                "MIN": "takes the smallest value", "MAX": "takes the largest value"}
_AGG_TARGET = {"SUM": "a total (all values added up)", "AVG": "an average", "COUNT": "a number of rows",
               "MIN": "the smallest value", "MAX": "the largest value"}


def _clause_with(parts: list[tuple[str, str]], fragment: str, default: str) -> str:
    low = fragment.lower()
    return next((c for c, text in parts if low in text.lower()), default)


def _more_rules(gold: str, student: str, s_parts, g_parts, s_all: str, g_all: str) -> list[Finding]:
    """Typical mistakes found by testing typical student errors on every task (scripts/mistake_audit.py)."""
    import difflib

    found = []
    s_code = re.sub(r"'[^']*'", "''", s_all)       # without text values, so words inside quotes don't count
    g_code = re.sub(r"'[^']*'", "''", g_all)

    # Text values compare exactly, including upper/lower case: 'sales' is not 'Sales'.
    g_literals = re.findall(r"'([^']*)'", g_all)
    for m in re.finditer(r"([\w.]+)\s*(=|<>|!=)\s*'([^']*)'", s_all):
        value = m.group(3)
        if value not in g_literals and any(v.lower() == value.lower() for v in g_literals):
            found.append(Finding(_clause_with(s_parts, m.group(0), "WHERE"),
                                 f"In {m.group(0)}, the text '{value}' is written with different upper/lower case "
                                 f"than in the table. SQL compares text exactly, so no row matches. Look at how "
                                 f"the value is written in the sample rows.", "text comparison is exact",
                                 student=m.group(0), concept_id="WHERE_FILTER"))
            break

    # A comma right before FROM: syntax error "near FROM".
    comma = re.search(r",\s*FROM\b", s_all, re.I)
    if comma:
        found.append(Finding("SELECT", "There is a comma right before FROM. Commas only go between two columns, "
                             "not after the last one.", "the SELECT list", student=comma.group(0),
                             concept_id="SELECT_BASICS"))

    # Typos in keywords ("SELEC") and column/table names ("frist_name").
    g_words = {w.lower() for w in re.findall(r"[A-Za-z_]\w*", g_code)}
    aliases = {a.lower() for a in re.findall(r"\bAS\s+([A-Za-z_]\w*)", s_code, re.I)}
    aliases |= {a.lower() for a in re.findall(r"\b(?:FROM|JOIN)\s+\w+\s+(?:AS\s+)?([A-Za-z_]\w*)", s_code, re.I)}
    for word in dict.fromkeys(re.findall(r"[A-Za-z_]\w*", s_code)):
        low = word.lower()
        if low in g_words or low in aliases or low in _SQL_WORDS or len(word) < 4:
            continue
        keyword = difflib.get_close_matches(word.upper(), _KEYWORDS, n=1, cutoff=0.8)
        name = difflib.get_close_matches(low, [w for w in g_words if len(w) >= 4], n=1, cutoff=0.8)
        if keyword or name:
            target = keyword[0] if keyword else name[0]
            kind = "keyword" if keyword else "name"
            found.append(Finding(_clause_with(s_parts, word, "SELECT"),
                                 f"{word} looks like a misspelled {kind}: did you mean {target}?",
                                 "spelling of keywords and names", student=word, concept_id="SELECT_BASICS"))
            break

    # A missing comma between two columns: SELECT first_name last_name reads last_name as a new name.
    s_select, g_select = _clause(s_parts, "SELECT"), _clause(g_parts, "SELECT")
    g_items = {i.strip().lower() for i in split_top_level(re.sub(r"(?i)^\s*DISTINCT\s+", "", g_select), ",")}
    for item in split_top_level(re.sub(r"(?i)^\s*DISTINCT\s+", "", s_select), ","):
        func = re.match(r"\s*([\w.]+)\s+(" + _AGGREGATES + r"|ROUND|CAST|COALESCE|UPPER|LOWER)\s*\(", item, re.I)
        if func:
            found.append(Finding("SELECT", f"Between {func.group(1)} and {func.group(2)}(...) a comma is missing, "
                                 f"so SQL can't read the column list.", "the SELECT list",
                                 student=f"{func.group(1)} {func.group(2)}", concept_id="SELECT_BASICS"))
            break
        two = re.fullmatch(r"\s*([\w.]+)\s+([\w.]+)\s*", item)
        if two and two.group(2).lower() != "as" and (
                two.group(2).lower() in g_items or two.group(2).split(".")[-1].lower() in g_words):
            found.append(Finding("SELECT", f"Between {two.group(1)} and {two.group(2)} a comma is missing. Without "
                                 f"it, SQL reads {two.group(2)} as a new name for {two.group(1)}, so you get one "
                                 f"column instead of two.", "the SELECT list", student=item.strip(),
                                 concept_id="SELECT_BASICS"))
            break

    # Aggregates and plain columns without GROUP BY: one single row for the whole table.
    s_top = _without_subqueries(s_select)
    if (re.search(_AGGREGATES + r"\s*\(", s_top, re.I) and not _clause(s_parts, "GROUP BY")
            and _clause(g_parts, "GROUP BY")):
        plain = [i.strip() for i in split_top_level(s_top, ",")
                 if i.strip() and not re.search(_AGGREGATES + r"\s*\(", i, re.I)]
        if plain:
            found.append(Finding("SELECT", f"The query mixes {plain[0]} with an aggregate function but has no "
                                 f"GROUP BY, so the whole table becomes one single group: you get one row, with "
                                 f"a random {plain[0]}.", "grouping rows", student=plain[0], concept_id="GROUP_BY"))

    # NOT EXISTS / NOT IN turned into EXISTS / IN.
    for neg in ("EXISTS", "IN"):
        pattern_not = rf"\bNOT\s+{neg}\s*\("
        if len(re.findall(pattern_not, g_code, re.I)) > len(re.findall(pattern_not, s_code, re.I)):
            pos = re.search(rf"(?<!NOT )\b{neg}\s*\(", s_code, re.I)
            if pos:
                found.append(Finding("WHERE", f"The query keeps rows for which a matching row exists ({neg} ...), "
                                     f"but the task asks for the rows where there is none.", "EXISTS vs. NOT EXISTS",
                                     student=neg, concept_id="EXISTS" if neg == "EXISTS" else "SUBQUERY"))
                break

    # LEFT JOIN turned into an inner join: rows without a match disappear.
    if re.search(r"\bLEFT\s+(OUTER\s+)?JOIN\b", g_code, re.I) and not re.search(r"\bLEFT\s+(OUTER\s+)?JOIN\b", s_code, re.I) \
            and re.search(r"\bJOIN\b", s_code, re.I):
        join = re.search(r"\b(?:INNER\s+)?JOIN\s+\w+", s_code, re.I)
        found.append(Finding("FROM", "An inner JOIN keeps only rows that have a match in both tables, so rows "
                             "without a match disappear. The task also needs those rows (with empty values).",
                             "inner vs. outer join", student=join.group(0) if join else "",
                             concept_id="OUTER_JOIN"))

    # A different aggregate on the same column: AVG(x) where the task needs SUM(x).
    g_aggs = {(f.upper(), a.strip().lower()) for f, a in re.findall(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(([^()]*)\)", g_code, re.I)}
    for f, a in re.findall(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(([^()]*)\)", s_code, re.I):
        other = [gf for gf, ga in g_aggs if ga == a.strip().lower() and gf != f.upper()]
        if other and (f.upper(), a.strip().lower()) not in g_aggs:
            found.append(Finding("SELECT", f"{f.upper()}({a.strip()}) {_AGG_MEANING[f.upper()]}, but the task asks "
                                 f"for {_AGG_TARGET[other[0]]}.", "choosing the aggregate function",
                                 student=f"{f}({a})", concept_id="AGGREGATES"))
            break

    # A boundary: > where the task needs >= (or the other way round), also against expressions (COUNT(*) >= 2).
    swap = {">=": ">", ">": ">=", "<=": "<", "<": "<="}
    gold_norm = norm(g_all)
    for m in re.finditer(r">=|<=|(?<![<>!=])>(?!=)|(?<![<>!=])<(?![=>])", s_all):
        op = m.group(0)
        if norm(s_all[:m.start()] + swap[op] + s_all[m.end():]) == gold_norm:
            around = re.search(r"[\w.()*]+\s*" + re.escape(op) + r"\s*[\w.()*']+", s_all[max(0, m.start() - 40):m.end() + 40])
            includes = op in (">=", "<=")
            found.append(Finding(_clause_with(s_parts, around.group(0) if around else op, "WHERE"),
                                 f"In {around.group(0) if around else op}, {op} "
                                 f"{'includes' if includes else 'leaves out'} the boundary value itself. Check "
                                 f"whether the task wants it {'left out' if includes else 'included'}.",
                                 "comparison operators and boundaries",
                                 student=around.group(0) if around else op, concept_id="WHERE_FILTER"))
            break

    # Sorting direction: same ORDER BY column, other direction.
    def directions(order: str) -> dict[str, str]:
        out = {}
        for item in split_top_level(order, ","):
            m = re.fullmatch(r"\s*(.+?)(?:\s+(ASC|DESC))?\s*", item, re.I)
            if m:
                out[m.group(1).strip().lower()] = (m.group(2) or "ASC").upper()
        return out
    s_dir, g_dir = directions(_clause(s_parts, "ORDER BY")), directions(_clause(g_parts, "ORDER BY"))
    for col, d in s_dir.items():
        if col in g_dir and g_dir[col] != d:
            word = "smallest (or A) first" if d == "ASC" else "largest (or Z) first"
            found.append(Finding("ORDER BY", f"The query sorts {col} {word}, but the task asks for the opposite "
                                 f"order.", "sorting direction", student=col, concept_id="ORDER_BY"))
            break

    # Tables combined without a condition: every row with every row.
    tables = re.findall(r"\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)", _without_subqueries(s_code), re.I)
    pairs = r"[A-Za-z_][\w]*\.[\w]+\s*=\s*[A-Za-z_][\w]*\.[\w]+|\b\w+_id\s*=\s*\w+_id\b"
    if len(set(t.lower() for t in tables)) >= 2 and len(re.findall(pairs, _without_subqueries(s_code), re.I)) < \
            len(re.findall(pairs, _without_subqueries(g_code), re.I)):
        second = tables[1]
        found.append(Finding("FROM", f"A condition that connects {tables[0]} and {second} is missing, so every row "
                             f"of one table is combined with every row of the other (far too many rows).",
                             "join conditions", student=second, concept_id="INNER_JOIN"))
    return found


_COMPARISON =re.compile(r"([A-Za-z_][\w.]*)\s*(<>|!=|>=|<=|=|>|<)\s*('[^']*'|\d+(?:\.\d+)?)")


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
            found.append(Finding(name, f"The student's query is missing {'an' if name[0] in 'AEIOU' else 'a'} {name} clause "
                                 f"(involving {', '.join(identifiers(g_text)) or 'values'}).",
                                 reference=f"{name} {g_text}"))
        elif name in ("WHERE", "HAVING"):
            found += _compare_lists(name, split_top_level(s_text, "AND"), split_top_level(g_text, "AND"),
                                    "condition")
        elif name in ("SELECT", "GROUP BY", "ORDER BY", "SET"):
            if name == "SELECT":
                strip_alias = lambda x: re.sub(r"\s+AS\s+\w+$", "", x, flags=re.I)   # noqa: E731
            elif name == "ORDER BY":
                strip_alias = lambda x: re.sub(r"\s+ASC$", "", x.strip(), flags=re.I)  # noqa: E731  ASC is the default
            else:
                strip_alias = lambda x: x  # noqa: E731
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

# Concept of a finding that has no concept_id of its own, by the clause it is about.
_CLAUSE_CONCEPTS = {
    "SELECT": "SELECT_BASICS", "FROM": "INNER_JOIN", "WHERE": "WHERE_FILTER", "filter": "WHERE_FILTER",
    "GROUP BY": "GROUP_BY", "HAVING": "HAVING", "ORDER BY": "ORDER_BY", "LIMIT": "LIMIT", "OFFSET": "LIMIT",
    "WITH": "CTE", "UNION ALL": "SET_OPERATIONS", "UNION": "SET_OPERATIONS", "INTERSECT": "SET_OPERATIONS",
    "EXCEPT": "SET_OPERATIONS", "UPDATE": "DML", "SET": "DML", "DELETE FROM": "DML", "INSERT INTO": "DML",
    "VALUES": "DML", "statement": "DML", "COUNT": "AGGREGATES",
}


# Concepts that say more than the clause name, most specific first. If the SQL fragments of a
# finding use one of them ("WHERE ... NOT EXISTS (...)"), the finding is about that concept
# rather than about WHERE in general.
_SPECIFIC_CONCEPTS = ("EXISTS", "SUBQUERY", "CASE_WHEN", "COUNT_DISTINCT", "OUTER_JOIN", "SET_OPERATIONS",
                      "NULL_HANDLING", "LIKE_PATTERN", "IN_BETWEEN", "INTEGER_DIVISION", "AGGREGATES")


def _conditions(fragment: str) -> set[str]:
    """Normalised top-level conditions of a fragment: 'a = 1 OR (b IS NULL AND c > 2)' -> {'a=1', '(b is null and c>2)'}."""
    parts = [p for piece in split_top_level(fragment, "AND") for p in split_top_level(piece, "OR")]
    return {norm(p) for p in parts if p.strip()}


def _differing_concepts(student: str, reference: str) -> tuple[list[str], list[str]]:
    """Concepts of the parts that differ between the student's and the reference fragment.

    Returns (missing, differing): `missing` are concepts the reference uses but the student doesn't
    (the strongest signal: "you need LIKE here"), `differing` are all concepts of the differing parts.
    Parts that are identical in both ('salary_chf IS NULL') are ignored, so a correct part never
    decides what a mistake is about.
    """
    s_parts, r_parts = _conditions(student), _conditions(reference)
    s_only, r_only = s_parts - r_parts, r_parts - s_parts
    if not s_only and not r_only:                     # not conditions (or identical): use everything
        s_only, r_only = {student}, {reference}
    in_student = set(detect_in_sql(" ".join(s_only)))
    in_reference = set(detect_in_sql(" ".join(r_only)))
    missing = [c for c in _SPECIFIC_CONCEPTS if c in in_reference - in_student]
    differing = [c for c in _SPECIFIC_CONCEPTS if c in in_reference | in_student]
    return missing, differing


def _with_concept(finding: Finding) -> Finding:
    """Fill in concept_id when a finding doesn't name one itself: from the SQL that differs, else its clause.

    The reference fragment is only used to choose the concept; it never leaves this function.
    """
    if finding.concept_id:
        return finding
    clause = finding.clause
    if clause not in ("approach", "statement"):
        missing, differing = _differing_concepts(finding.student, finding.reference)
        specific = (missing or differing or [""])[0]
        if specific:
            return replace(finding, concept_id=specific)
    if clause.startswith("JOIN "):
        outer = re.search(r"\b(?:LEFT|RIGHT|FULL)\b", finding.student + " " + finding.reference, re.I)
        concept = "OUTER_JOIN" if outer or "type of join" in finding.message else "INNER_JOIN"
    else:
        concept = _CLAUSE_CONCEPTS.get(clause, "")
    return replace(finding, concept_id=concept) if concept else finding


_NOT_COLUMNS = {"not", "exists", "select", "case", "null"}


def _first_column(condition: str) -> str:
    """'e.job_title LIKE ...' -> 'job_title' (the column a condition is about, lower case)."""
    for word in re.findall(r"[A-Za-z_][\w.]*", re.sub(r"'[^']*'", " ", condition)):
        if word.lower() not in _NOT_COLUMNS:
            return word.split(".")[-1].lower()
    return ""


def _split_or(finding: Finding) -> list[Finding]:
    """One finding per wrong OR branch instead of one for the whole OR expression.

    'job_title = 'Manager' OR salary_chf = 'null'' vs. the reference 'salary_chf IS NULL OR job_title LIKE ...'
    are two mistakes. Branches are paired by the column they test; identical branches are dropped.
    """
    if finding.clause not in ("WHERE", "HAVING") or not finding.student or not finding.reference:
        return [finding]
    s_parts = [p.strip() for p in split_top_level(finding.student, "OR") if p.strip()]
    r_parts = [p.strip() for p in split_top_level(finding.reference, "OR") if p.strip()]
    if len(s_parts) < 2 and len(r_parts) < 2:
        return [finding]
    r_norm = {norm(p) for p in r_parts}
    s_norm = {norm(p) for p in s_parts}
    s_left = [p for p in s_parts if norm(p) not in r_norm]
    r_left = [p for p in r_parts if norm(p) not in s_norm]
    out = []
    for s in s_left:
        match = next((r for r in r_left if _first_column(r) and _first_column(r) == _first_column(s)), None)
        exact = re.fullmatch(r"([\w.]+)\s*=\s*'([^']*)'", s)
        if match and exact and re.search(r"\bLIKE\s+'[^']*[%_][^']*'", match, re.I):
            r_left.remove(match)
            out.append(Finding(finding.clause, f"{s} only finds rows where {exact.group(1)} is exactly "
                               f"'{exact.group(2)}', but the task asks for values that contain or start with it.",
                               "LIKE patterns with % and _", student=s, reference=match, concept_id="LIKE_PATTERN"))
        elif match:
            r_left.remove(match)
            out.append(Finding(finding.clause, f"The condition on {_first_column(s)} is different from what the "
                               f"task needs.", student=s, reference=match))
        else:
            out.append(Finding(finding.clause, f"The {finding.clause} clause has a condition that the task does "
                               f"not need, or that is wrong.", student=s))
    for r in r_left:
        out.append(Finding(finding.clause, f"The {finding.clause} clause is missing an alternative (OR) "
                           f"involving {_first_column(r) or 'another condition'}.", reference=r))
    return out or [finding]


def _matching_paren(sql: str, open_pos: int) -> int:
    """Index of the ')' that closes the '(' at open_pos (or len(sql))."""
    depth = 0
    for i in range(open_pos, len(sql)):
        if sql[i] == "(":
            depth += 1
        elif sql[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(sql)


_CTE_START = re.compile(r"\s*([A-Za-z_]\w*)\s*(\([^()]*\))?\s+AS\s*\(", re.I)


def split_with(sql: str) -> tuple[list[tuple[str, str]], str]:
    """'WITH a AS (q1), b AS (q2) SELECT ...' -> ([('a', 'q1'), ('b', 'q2')], 'SELECT ...').

    ([], sql) for a query without WITH.
    """
    text = _strip_comments(sql).strip().rstrip(";")
    head = re.match(r"\s*WITH\s+(RECURSIVE\s+)?", text, re.I)
    if not head:
        return [], sql
    pos, ctes = head.end(), []
    while True:
        m = _CTE_START.match(text, pos)
        if not m:
            break
        close = _matching_paren(text, m.end() - 1)
        ctes.append((m.group(1), text[m.end():close].strip()))
        pos = close + 1
        comma = re.match(r"\s*,", text[pos:])
        if not comma:
            break
        pos += comma.end()
    return (ctes, text[pos:].strip()) if ctes else ([], sql)


def cte_span(sql: str, name: str) -> tuple[int, int] | None:
    """(start, end) of the body of the WITH part `name` in a query."""
    m = re.search(r"\b" + re.escape(name) + r"\s*(\([^()]*\))?\s+AS\s*\(", sql, re.I)
    return (m.end(), _matching_paren(sql, m.end() - 1)) if m else None


def diagnose(gold_sql: str, student_sql: str, task_text: str = "") -> list[Finding]:
    """All findings for a student's query: known mistake patterns first, then clause differences.

    Queries with WITH are compared part by part: each named WITH part with the reference part of
    the same name (or position), then the main query. Findings inside a WITH part have the clause
    "WITH <name>", so they can be marked inside that part.
    """
    g_ctes, g_main = split_with(gold_sql)
    s_ctes, s_main = split_with(student_sql)
    if not g_ctes or not s_ctes:
        return _diagnose_level(gold_sql, student_sql, task_text)
    found: list[Finding] = []
    s_by_name = {n.lower(): b for n, b in s_ctes}
    for i, (name, g_body) in enumerate(g_ctes):
        s_name, s_body = (name, s_by_name[name.lower()]) if name.lower() in s_by_name else (
            s_ctes[i] if i < len(s_ctes) else (name, None))
        if s_body is None:
            found.append(Finding("WITH", f"The query has no WITH part like {name}, which the task needs.",
                                 reference=g_body, concept_id="CTE"))
            continue
        for f in _diagnose_level(g_body, s_body, task_text):
            found.append(replace(f, clause=f"WITH {s_name}", message=f"In the WITH part {s_name}: {f.message}"))
    found += _diagnose_level(g_main, s_main, task_text)
    seen, out = set(), []
    for f in found:
        if f.message not in seen:
            seen.add(f.message)
            out.append(f)
    return out


_SET_RE = re.compile(r"\b(UNION\s+ALL|UNION|INTERSECT|EXCEPT)\b", re.I)


def split_set(sql: str) -> tuple[list[str], list[str], list[tuple[int, int]]]:
    """Top-level set operations: (branches, operators, branch spans in the original text).

    'SELECT a FROM t EXCEPT SELECT a FROM u' -> (['SELECT a FROM t', 'SELECT a FROM u'], ['EXCEPT'], [...]).
    """
    matches = _top_level_matches(_SET_RE, sql)
    starts = [0] + [m.end() for m in matches]
    ends = [m.start() for m in matches] + [len(sql)]
    spans = list(zip(starts, ends))
    ops = [re.sub(r"\s+", " ", m.group(1).upper()) for m in matches]
    return [sql[a:b].strip().rstrip(";") for a, b in spans], ops, spans


def _same_query(a: str, b: str) -> bool:
    """Equal apart from spacing and the case of keywords/names. Text in quotes must match exactly."""
    def canon(sql: str) -> str:
        parts = re.split(r"('(?:[^']|'')*')", _strip_comments(sql).strip().rstrip(";").strip())
        return "".join(p if p.startswith("'") else re.sub(r"\s+", " ", p).lower().replace(" (", "(")
                       for p in parts)
    return canon(a) == canon(b)


def _diagnose_level(gold_sql: str, student_sql: str, task_text: str = "") -> list[Finding]:
    """One query (or WITH part): identical -> nothing; same set operations -> branch by branch."""
    if _same_query(gold_sql, student_sql):
        return []
    g_branches, g_ops, _ = split_set(gold_sql)
    s_branches, s_ops, _ = split_set(student_sql)
    if not g_ops or g_ops != s_ops:
        return _diagnose_one(gold_sql, student_sql, task_text)
    found = []
    for i, (g, s) in enumerate(zip(g_branches, s_branches)):
        where = "before" if i == 0 else "after"
        op = g_ops[0] if i == 0 else g_ops[i - 1]
        for f in _diagnose_one(g, s, task_text):
            found.append(replace(f, clause=f"PART {i + 1}",
                                 message=f"In the part {where} {op}: {f.message}"))
    return found


def _diagnose_one(gold_sql: str, student_sql: str, task_text: str = "") -> list[Finding]:
    """diagnose() for one query level without WITH parts."""
    rules = _rule_findings(gold_sql, student_sql, task_text)
    clauses = [part for f in _compare_clauses(gold_sql, student_sql) for part in _split_or(f)]
    # A rule already explains a clause: drop the plain difference for that clause, keep the rule.
    # Unless the difference is about another concept as well (WHERE has "= NULL" AND a missing LIKE):
    # then it is a second mistake in the same clause and stays.
    explained: dict[str, set[str]] = {}
    for f in rules:
        explained.setdefault(f.clause, set()).add(f.concept_id)

    kept = []
    for f in clauses:
        if f.clause not in explained or f.clause == "approach":
            kept.append(f)
            continue
        if f.clause == "SELECT" and "DISTINCT" in explained["SELECT"]:
            # The DISTINCT rule covers the missing keyword; a wrong column next to it is a second mistake.
            ref = re.sub(r"^\s*DISTINCT\s+", "", f.reference, flags=re.I)
            if norm(ref) != norm(f.student):
                kept.append(replace(f, reference=ref, concept_id="SELECT_BASICS"))
            continue
        missing, _ = _differing_concepts(f.student, f.reference)
        new = [c for c in missing if c not in explained[f.clause]]
        if new:  # a second mistake in the same clause: label it with the concept the rule doesn't cover
            kept.append(replace(f, concept_id=new[0]))
    clauses = kept
    # Filter findings repeat what a clause difference already says when the queries are close.
    if not any(f.clause == "approach" for f in clauses):
        covered = " ".join(norm(f.student + " " + f.reference) for f in clauses)
        rules = [f for f in rules if f.clause != "filter" or norm(f.reference).split()[0] not in covered
                 or f.student]
    # ... and what another rule already says about the same column ("department = Sales" has no quotes).
    rule_parts = " ".join(norm(f.student) for f in rules if f.clause != "filter" and f.student)
    rules = [f for f in rules if f.clause != "filter" or not _first_column(f.reference)
             or _first_column(f.reference) not in rule_parts]
    return [_with_concept(f) for f in rules + clauses]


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


MARK_SYMBOLS = "①②③④⑤⑥⑦⑧⑨"


def locate(student_sql: str, findings: list[Finding]) -> list[tuple[int, int, int]]:
    """Where the findings are in the student's query: [(start, end, finding index), ...], sorted by start.

    Uses each finding's `student` fragment (whitespace may differ). Findings about something missing
    (no fragment), long fragments (a whole clause) and fragments overlapping an earlier mark get no mark.
    """
    marks: list[tuple[int, int, int]] = []
    # Where each top-level clause is, so a mark lands in the clause the finding is about
    # ("company_name" in ORDER BY, not the same word in SELECT).
    keywords = _top_level_matches(_CLAUSE_RE, student_sql)
    spans = {}
    for k, m in enumerate(keywords):
        end = keywords[k + 1].start() if k + 1 < len(keywords) else len(student_sql)
        spans.setdefault(re.sub(r"\s+", " ", m.group(1).upper()), (m.start(), end))
    for i, f in enumerate(findings):
        tokens = (f.student or "").split()
        if not tokens or len(" ".join(tokens)) > 120:
            continue
        pattern = r"\s*".join(re.escape(t) for t in tokens)
        lo, hi = spans.get(f.clause, (0, len(student_sql)))
        if f.clause.startswith("WITH "):
            lo, hi = cte_span(student_sql, f.clause[5:]) or (0, len(student_sql))
        elif f.clause.startswith("PART "):
            branch_spans = split_set(student_sql)[2]
            n = int(f.clause[5:]) - 1
            lo, hi = branch_spans[n] if 0 <= n < len(branch_spans) else (0, len(student_sql))
        everywhere = list(re.finditer(pattern, student_sql, re.I))
        matches = [m for m in everywhere if lo <= m.start() < hi] or everywhere
        for m in matches:
            if not any(m.start() < end and start < m.end() for start, end, _ in marks):
                marks.append((m.start(), m.end(), i))
                break
    return sorted(marks)


def numbered_problems(student_sql: str, findings: list[Finding]) -> list[tuple[str, Finding]]:
    """The findings with the symbol the student sees in their query ('①'), or '' when not marked.

    Numbers follow the order of the marks in the query, so ① is always the first mark from the left.
    """
    marks = locate(student_sql, findings)
    symbol = {i: MARK_SYMBOLS[n] for n, (_, _, i) in enumerate(marks[:len(MARK_SYMBOLS)])}
    return [(symbol.get(i, ""), f) for i, f in enumerate(findings)]
