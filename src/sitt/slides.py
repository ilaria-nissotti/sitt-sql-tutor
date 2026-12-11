"""What SITT knows about a student's lecture slides: numbers and concept ids, nothing else.

The slides themselves never reach this code. The browser component
(components/slide_picker.js) reads the PDFs on the student's computer and sends
only a list like

    {"v": 2, "r": "3f9a01c2",                             # version, rules the slides were matched with
     "lectures": [34, 41],                                # slides per lecture
     "hits": [[2, 12, "HAVING", 5, 1, 1], ...]}           # lecture, slide, concept, score, in title?, example?

`validate()` accepts exactly that shape and rejects everything else, so slide
text can't get in here even by mistake. `SlideMap` answers the questions the
app needs:

    where is a concept introduced?          intro("HAVING")      -> (2, 12)
    which tasks fit lecture 3?              tasks_for_lecture(tasks, 3)
    which slides is a task based on?        task_slides(task, 3)
    where should a hint link to?            link_for(["SUBQUERY", "WHERE_FILTER"])

The map lives only in the Streamlit session (st.session_state). Never write it
to disk or logs.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
import re
from dataclasses import dataclass

from sitt.concepts import is_known

MAX_LECTURES = 60
MAX_SLIDES_PER_LECTURE = 1000
MAX_HITS = 60_000
MAX_SCORE = 99

#: A lecture "teaches" a concept if it has it in a slide title or on at least this many slides.
TAUGHT_ON_SLIDES = 3

#: Concepts that hardly any lecture has a slide about. Tasks are not hidden just because
#: the slides don't mention them.
INCIDENTAL_CONCEPTS = frozenset({"SELECT_BASICS", "INTEGER_DIVISION"})


class SlideMapError(ValueError):
    """The browser sent something that is not a valid slide map."""


@dataclass(frozen=True)
class Hit:
    lecture: int     # 1-based, in the order the student set
    slide: int       # 1-based page number in that lecture's PDF
    concept: str     # concept id
    score: int       # how strongly the slide is about the concept
    in_title: bool   # concept appears in the slide title
    example: bool = False   # the slide shows an SQL query that uses the concept's syntax


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate(payload, rules: str | None = None) -> SlideMap:
    """Turn what the browser sent into a SlideMap, or raise SlideMapError.

    Accepted: {"v": 2, "r": rules id, "lectures": [int, ...],
               "hits": [[int, int, known concept id, int, 0|1, 0|1], ...]}.
    No other keys, no other strings, no text of any kind.

    rules: the id of the concept rules the app uses now (sitt.slide_picker.rules_id). If given, the
    slides must have been matched with exactly these rules; results computed by an older version of
    the page (a tab left open while the app was updated) are rejected, so they can't give wrong links.
    Without it (tests, tools), the older format {"v": 1, ..., hits of 5 values} is accepted too.
    """
    if not isinstance(payload, dict):
        raise SlideMapError("Unexpected structure.")
    version = payload.get("v")
    if not _is_int(version) or version not in (1, 2):
        raise SlideMapError("Unknown version.")
    expected_keys = {"v", "lectures", "hits"} | ({"r"} if version == 2 else set())
    if set(payload) != expected_keys:
        raise SlideMapError("Unexpected structure (unexpected or missing keys).")
    if version == 2 and not (isinstance(payload["r"], str) and re.fullmatch(r"[0-9a-f]{8}", payload["r"])):
        raise SlideMapError("Invalid rules id.")
    if rules is not None and (version != 2 or payload["r"] != rules):
        raise SlideMapError("Your slides were read by an older version of this page. "
                            "Reload the page (F5) and they are read again automatically.")
    hit_len = 6 if version == 2 else 5

    lectures = payload["lectures"]
    if not isinstance(lectures, list) or len(lectures) > MAX_LECTURES:
        raise SlideMapError("'lectures' must be a list of at most %d numbers." % MAX_LECTURES)
    if not all(_is_int(n) and 0 <= n <= MAX_SLIDES_PER_LECTURE for n in lectures):
        raise SlideMapError("'lectures' may only contain slide counts.")

    raw_hits = payload["hits"]
    if not isinstance(raw_hits, list) or len(raw_hits) > MAX_HITS:
        raise SlideMapError("'hits' must be a list of at most %d entries." % MAX_HITS)
    hits = []
    for h in raw_hits:
        if not (isinstance(h, list) and len(h) == hit_len):
            raise SlideMapError("Every hit must be [lecture, slide, concept, score, in_title, example].")
        lecture, slide, concept, score, in_title = h[:5]
        example = h[5] if hit_len == 6 else 0
        if not (_is_int(lecture) and 1 <= lecture <= len(lectures)):
            raise SlideMapError("Hit refers to a lecture that doesn't exist.")
        if not (_is_int(slide) and 1 <= slide <= lectures[lecture - 1]):
            raise SlideMapError("Hit refers to a slide that doesn't exist.")
        if not (isinstance(concept, str) and is_known(concept)):
            raise SlideMapError("Hit names an unknown concept.")  # never echo the value: it could be text
        if not (_is_int(score) and 0 <= score <= MAX_SCORE):
            raise SlideMapError("Hit has an invalid score.")
        for flag in (in_title, example):
            if flag not in (0, 1) or isinstance(flag, bool):
                raise SlideMapError("Hit has an invalid flag.")
        hits.append(Hit(lecture, slide, concept, score, bool(in_title), bool(example)))

    return SlideMap(slide_counts=tuple(lectures), hits=tuple(hits))


@dataclass(frozen=True)
class SlideMap:
    slide_counts: tuple[int, ...]   # slides per lecture
    hits: tuple[Hit, ...]

    # ------------------------------------------------------------ overview

    @property
    def lectures(self) -> int:
        return len(self.slide_counts)

    @property
    def total_slides(self) -> int:
        return sum(self.slide_counts)

    @property
    def is_empty(self) -> bool:
        return not self.slide_counts

    def concepts_found(self) -> set[str]:
        return {h.concept for h in self.hits}

    # ------------------------------------------------------------ where concepts are introduced

    def _ranked(self, concept: str) -> list[Hit]:
        """The slides of a concept, best first.

        Lecture: the first one that really covers the concept, i.e. has it in a slide title or on at
        least TAUGHT_ON_SLIDES slides. A single mention (course overview, agenda, outlook) is not
        enough. Without such a lecture, all slides count.
        Within it: the highest score first (title + several matches of the concept's own syntax,
        e.g. "IS NULL", "LIKE '%...'"), earlier slides first on a tie. So a slide that explains and
        shows the concept wins over one that only uses it once.
        """
        own = [h for h in self.hits if h.concept == concept]
        if not own:
            return []
        by_lecture: dict[int, list[Hit]] = {}
        for h in own:
            by_lecture.setdefault(h.lecture, []).append(h)
        taught = [lec for lec, hs in sorted(by_lecture.items())
                  if any(h.in_title for h in hs) or len({h.slide for h in hs}) >= TAUGHT_ON_SLIDES]
        pool = by_lecture[taught[0]] if taught else own
        return sorted(pool, key=lambda h: (-h.score, h.lecture, h.slide))

    def intro(self, concept: str) -> tuple[int, int] | None:
        """(lecture, slide) that best introduces a concept (see _ranked)."""
        ranked = self._ranked(concept)
        return (ranked[0].lecture, ranked[0].slide) if ranked else None

    def _for_hint(self, concept: str) -> list[Hit]:
        """Slides to explain a mistake, best first: slides that show the concept in an SQL example
        (e.g. a query with "WHERE salary IS NULL") before slides that only talk about it."""
        return sorted(self._ranked(concept), key=lambda h: not h.example)   # stable: keeps the score order

    def explain(self, concept: str) -> tuple[int, int] | None:
        """(lecture, slide) a hint about this concept should link to (see _for_hint)."""
        ranked = self._for_hint(concept)
        return (ranked[0].lecture, ranked[0].slide) if ranked else None

    def alternatives(self, concept: str, n: int = 2) -> list[tuple[int, int]]:
        """The next best slides to explain a concept, in slide order (for "also see ...")."""
        return sorted((h.lecture, h.slide) for h in self._for_hint(concept)[1:1 + n])

    def intro_lecture(self, concept: str) -> int | None:
        place = self.intro(concept)
        return place[0] if place else None

    def introduced_in(self, lecture: int) -> list[str]:
        """Concepts introduced in this lecture, in slide order."""
        found = [(self.intro(c), c) for c in self.concepts_found()]
        return [c for place, c in sorted((p, c) for p, c in found if p and p[0] == lecture)]

    def covered_up_to(self, lecture: int) -> set[str]:
        return {c for c in self.concepts_found() if (self.intro_lecture(c) or 10**6) <= lecture}

    # ------------------------------------------------------------ tasks

    def task_lecture(self, task) -> int | None:
        """The lecture after which a task can be solved: the latest lecture that introduces one of
        its concepts. None if the task needs a concept the slides don't cover."""
        lectures = []
        for c in task.concepts:
            lec = self.intro_lecture(c)
            if lec is None:
                if c in INCIDENTAL_CONCEPTS:
                    continue
                return None
            lectures.append(lec)
        return max(lectures) if lectures else None

    def tasks_for_lecture(self, tasks: Iterable, lecture: int) -> list:
        """Tasks that practice this lecture: solvable with lectures 1..lecture and using at least one
        concept introduced in it. Easiest first."""
        chosen = [t for t in tasks if self.task_lecture(t) == lecture]
        return sorted(chosen, key=lambda t: (t.difficulty or 99, t.id))

    def task_slides(self, task, lecture: int | None = None) -> list[tuple[int, int]]:
        """Introducing slides of the task's concepts (only those of `lecture`, if given), in order."""
        places = {self.intro(c) for c in task.concepts if c not in INCIDENTAL_CONCEPTS}
        places.discard(None)
        if lecture is not None:
            places = {p for p in places if p[0] == lecture}
        return sorted(places)

    # ------------------------------------------------------------ hints

    def link_for(self, concepts: Sequence[str]) -> tuple[str, int, int] | None:
        """(concept, lecture, slide) for a hint: the first concept in the list that the slides cover,
        linked to the slide that explains it best (an example if there is one)."""
        for c in concepts:
            place = self.explain(c)
            if place:
                return c, place[0], place[1]
        return None


def format_slides(places: Sequence[tuple[int, int]]) -> str:
    """[(3, 10), (3, 14), (4, 2)] -> 'Lecture 3, slides 10, 14; Lecture 4, slide 2'."""
    by_lecture: dict[int, list[int]] = {}
    for lecture, slide in places:
        by_lecture.setdefault(lecture, []).append(slide)
    parts = []
    for lecture, slides in by_lecture.items():
        word = "slide" if len(slides) == 1 else "slides"
        parts.append(f"Lecture {lecture}, {word} {', '.join(map(str, slides))}")
    return "; ".join(parts)
