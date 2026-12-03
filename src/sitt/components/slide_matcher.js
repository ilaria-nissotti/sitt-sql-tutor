// Matching lecture slides to SITT's concepts. Runs in the student's browser.
//
// Pure functions without any browser or network access, so they can be tested with Node.
// slide_picker.py joins this file and slide_picker.js into one module for Streamlit.
//
// Privacy: these functions only ever RETURN numbers and concept ids (see buildPayload).
// Slide text and titles stay inside the browser.

const MIN_SCORE = 2;    // a slide covers a concept from this score on
const TITLE_WEIGHT = 3; // a match in the slide title counts this much
const BODY_CAP = 3;     // more than this many matches in the body don't add anything
// The slide shows an SQL statement (an example), not only text about it.
const SQL_EXAMPLE = /\bselect\b[\s\S]{0,400}?\bfrom\b|\bupdate\b[\s\S]{0,200}?\bset\b|\binsert\s+into\b|\bdelete\s+from\b|\bcreate\s+table\b/i;

function compileConcepts(concepts) {
  return concepts.map((c) => ({
    id: c.id,
    patterns: (c.slide || []).map((p) => new RegExp(p, "gi")),
    titleWords: (c.title || []).map((w) => w.toLowerCase()),
  }));
}

// Title of a slide: the text in the largest font in the top 40 % of the page.
// items: [{str, height, y}] with y measured from the BOTTOM of the page (PDF coordinates).
function slideTitle(items, pageHeight) {
  const top = items.filter((it) => it.str.trim() && it.y >= pageHeight * 0.6);
  if (!top.length) return "";
  const biggest = Math.max(...top.map((it) => it.height));
  return top
    .filter((it) => it.height >= biggest * 0.9)
    .sort((a, b) => b.y - a.y)
    .map((it) => it.str.trim())
    .join(" ")
    .slice(0, 200);
}

function countMatches(regex, text) {
  regex.lastIndex = 0;
  let n = 0;
  while (regex.exec(text) !== null) {
    n += 1;
    if (n >= BODY_CAP) break;
    if (regex.lastIndex === 0) break; // safety for zero-length matches
  }
  regex.lastIndex = 0;
  return n;
}

// [[conceptId, score, titleHit, example]] for one slide, only concepts with score >= MIN_SCORE.
// example = 1: the concept's own syntax is in the slide body AND the slide shows an SQL statement.
function matchSlide(text, title, compiled) {
  const lowTitle = (title || "").toLowerCase();
  const isExample = SQL_EXAMPLE.test(text || "");
  const hits = [];
  for (const c of compiled) {
    const titleHit =
      c.titleWords.some((w) => lowTitle.includes(w)) ||
      c.patterns.some((re) => countMatches(re, title || "") > 0);
    let body = 0;
    for (const re of c.patterns) {
      body += countMatches(re, text || "");
      if (body >= BODY_CAP) break;
    }
    const score = (titleHit ? TITLE_WEIGHT : 0) + Math.min(body, BODY_CAP);
    if (score >= MIN_SCORE) hits.push([c.id, score, titleHit ? 1 : 0, isExample && body > 0 ? 1 : 0]);
  }
  return hits;
}

// lectures: [{pages: [{text, title}]}] in lecture order.
// Returns the ONLY thing that is sent to the server:
//   {v: 2, r: rules id, lectures: [slides per lecture],
//    hits: [[lecture, slide, conceptId, score, titleHit, example]]}
// rules: the id Python sent for the concept list (8 hex characters); Python rejects results
// computed with other rules.
function buildPayload(lectures, compiled, rules) {
  const hits = [];
  lectures.forEach((lec, li) => {
    lec.pages.forEach((page, pi) => {
      for (const [id, score, t, ex] of matchSlide(page.text, page.title, compiled)) {
        hits.push([li + 1, pi + 1, id, score, t, ex]);
      }
    });
  });
  const r = /^[0-9a-f]{8}$/.test(rules || "") ? rules : "00000000";
  return { v: 2, r, lectures: lectures.map((l) => l.pages.length), hits };
}

// Natural sort for file names: "L2.pdf" before "L10.pdf".
function naturalCompare(a, b) {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}
