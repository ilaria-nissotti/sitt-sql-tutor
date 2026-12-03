"""The SQL concepts that connect lecture slides, tasks and mistakes.

The list lives in data/concepts.json, so Python and the browser component
(which matches slides to concepts) always use the same ids:

    slides    matched to concepts in the student's browser
    tasks     tagged with concepts (Excel column "Concepts", or detected from the gold SQL)
    mistakes  diagnosis findings carry a concept id

    from sitt.concepts import load_concepts, detect_in_sql
    detect_in_sql("SELECT dept, COUNT(*) FROM e GROUP BY dept HAVING COUNT(*) > 3")
    # ('SELECT_BASICS', 'AGGREGATES', 'GROUP_BY', 'HAVING')
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache

from sitt.paths import DATA_DIR

CONCEPTS_FILE = DATA_DIR / "concepts.json"
_ID_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")


@dataclass(frozen=True)
class Concept:
    id: str                      # e.g. "HAVING"; used in Excel, so never rename
    name: str                    # shown to students, e.g. "Filtering groups with HAVING"
    slide: tuple[str, ...]       # regex patterns searched in slide text (browser side)
    title: tuple[str, ...]       # words that mark a slide title as introducing the concept
    sql: tuple[str, ...]         # regex patterns that detect the concept in gold SQL
    card: str                    # short explanation, shown when there are no slides


@lru_cache(maxsize=None)
def load_concepts() -> tuple[Concept, ...]:
    """All concepts, in the order of the file. Raises ValueError if the file is inconsistent."""
    raw = json.loads(CONCEPTS_FILE.read_text(encoding="utf-8"))
    concepts = []
    for entry in raw["concepts"]:
        c = Concept(id=entry["id"], name=entry["name"], slide=tuple(entry.get("slide", ())),
                    title=tuple(t.lower() for t in entry.get("title", ())),
                    sql=tuple(entry.get("sql", ())), card=entry["card"])
        if not _ID_RE.match(c.id):
            raise ValueError(f"{CONCEPTS_FILE.name}: invalid concept id {c.id!r} (use UPPER_CASE).")
        for pattern in c.slide + c.sql:
            try:
                re.compile(pattern)
            except re.error as e:
                raise ValueError(f"{CONCEPTS_FILE.name}: bad pattern in {c.id}: {pattern!r} ({e})") from e
        concepts.append(c)
    ids = [c.id for c in concepts]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"{CONCEPTS_FILE.name}: duplicate concept ids {sorted(duplicates)}.")
    return tuple(concepts)


@lru_cache(maxsize=None)
def concept_ids() -> frozenset[str]:
    return frozenset(c.id for c in load_concepts())


def is_known(concept_id: str) -> bool:
    return concept_id in concept_ids()


def get_concept(concept_id: str) -> Concept:
    for c in load_concepts():
        if c.id == concept_id:
            return c
    raise KeyError(f"Unknown concept '{concept_id}'.")


def parse_concept_list(text, where: str = "") -> tuple[str, ...]:
    """'GROUP_BY, having' -> ('GROUP_BY', 'HAVING'). Unknown ids raise ValueError."""
    ids = tuple(dict.fromkeys(p.strip().upper() for p in re.split(r"[,;\s]+", str(text or "")) if p.strip()))
    unknown = [i for i in ids if not is_known(i)]
    if unknown:
        raise ValueError(f"{where}unknown concept id(s) {unknown}. Known ids are listed in {CONCEPTS_FILE.name}.")
    return ids


def mentioned_in(text: str, concept_id: str) -> bool:
    """Does a text (e.g. a hint) talk about this concept? Title words as whole words, or a slide pattern."""
    concept = get_concept(concept_id)
    low = (text or "").lower()
    for word in concept.title:
        w = word.strip()
        if w and re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
            return True
    return any(re.search(p, text or "", re.I) for p in concept.slide)


# Concepts nearly every query uses. A hint that says "WHERE clause" is not necessarily about filtering.
GENERIC_CONCEPTS = frozenset({"SELECT_BASICS", "WHERE_FILTER"})


def order_for_hint(hint_text: str, mistakes: list[str], task_concepts: list[str],
                   already_linked: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Concepts to link a hint to, best first.

    mistakes:       concepts of the diagnosed mistakes, most important first
    task_concepts:  the task's own concepts, as a fallback
    already_linked: concepts linked under the earlier hints of this task

    Each hint usually talks about one of the mistakes ("compare with NULL using IS NULL").
    Mistake concepts the hint actually mentions come first, so the link matches the hint. Only
    mistake concepts are matched against the text, never the fallback.
    Generic concepts (WHERE, SELECT) are weak evidence: almost every hint says "the WHERE clause".
    If a hint names only those, and they were already linked, the next hint moves on to a mistake
    that has no link yet (hint 1 "WHERE MID = MID is always true" -> WHERE slide, hint 2 about the
    missing lookup -> subquery slide), instead of showing the same slide again.
    """
    mentioned = [c for c in mistakes if mentioned_in(hint_text, c)]
    specific = [c for c in mentioned if c not in GENERIC_CONCEPTS]
    fresh = [c for c in mistakes if c not in already_linked]
    if specific:
        lead = specific + mentioned
    elif fresh and all(c in already_linked for c in mentioned):
        lead = fresh
    else:
        lead = mentioned
    return list(dict.fromkeys(lead + list(mistakes) + list(task_concepts)))


# --------------------------------------------------------------------------- #
# Detecting concepts in SQL (used to tag tasks that have no "Concepts" column)
# --------------------------------------------------------------------------- #

_TABLE_REF = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)", re.I)


def _is_self_join(sql: str) -> bool:
    """The same table appears twice in FROM/JOIN at the same query level (roughly)."""
    tables = [t.lower() for t in _TABLE_REF.findall(sql)]
    comma_tables = re.findall(r"\bFROM\s+([A-Za-z_]\w*)(?:\s+(?:AS\s+)?\w+)?\s*,\s*([A-Za-z_]\w*)", sql, re.I)
    tables += [t.lower() for pair in comma_tables for t in pair[1:]]
    return any(tables.count(t) > 1 for t in set(tables)) and not re.search(r"\(\s*SELECT\b", sql, re.I)


def detect_in_sql(sql: str) -> tuple[str, ...]:
    """Concepts that a (gold) query uses, in concept-list order."""
    found = {c.id for c in load_concepts() if any(re.search(p, sql or "", re.I) for p in c.sql)}
    if _is_self_join(sql or ""):
        found.add("SELF_JOIN")
    return tuple(c.id for c in load_concepts() if c.id in found)
