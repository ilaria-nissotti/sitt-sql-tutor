# Plan: lecture slides in SITT (level 1) and publishing on Streamlit

> **Status (2 Dec 2026)**
> - **Done: Phase 1** (concept list, task tags detected from gold SQL, concept ids on diagnosis findings).
>   Still to do: a coverage report and new tasks for concepts that have few tasks.
> - **Done: Phase 2** (the browser component keeps the PDFs local). Tested end to end in headless Edge with
>   made-up lecture PDFs: no uploads, and no slide words in any request or WebSocket message.
>   Still to do: repeat with real slides by hand, in Firefox, on a Mac, and on Streamlit Cloud.
> - **Done: Phase 3** (matcher in the browser, `validate()` and `SlideMap` in Python), plus the check page
>   `scripts/slides_check.py`. Still to do: tune the matching on real slides.
> - **Next: Phase 4** (use it in `scripts/app.py`), then Phase 5 (deploy).

**Goal.** Students open their own lecture slides in SITT. SITT then
1. offers practice tasks that match what their lectures cover ("Practise lecture 3"),
2. shows which slides a task is based on ("Based on your Lecture 3, slides 10–14"), and
3. links each hint to the slide that explains the mistake ("📖 Lecture 3, slide 12"), with a preview.

It has to work with any course's slides and with next year's version. The app is published on Streamlit Community Cloud so testers only need a link.

**Hard rule: nothing from the slides leaves the student's computer.** No PDF, no slide text, no slide titles, no file names. The server only ever receives lecture numbers, slide numbers and concept IDs from SITT's own fixed list.

---

## 1. How it works

```
Student's browser (local)                                   Streamlit Community Cloud
┌─────────────────────────────────────────────┐             ┌──────────────────────────────┐
│ Slide component (JavaScript, runs here)     │             │ SITT (Python)                │
│                                             │             │                              │
│ 1. student opens PDFs (no upload)           │             │ concept list ─┐              │
│ 2. pdf.js reads the text of each slide      │  receives:  │               │              │
│ 3. text matched against the concept list    │  lecture +  │ task bank ────┤ task picker  │
│ 4. result: (lecture 3, slide 12, HAVING)    │  slide nos. │ tagged with   │ "lecture 3"  │
│ 5. PDFs kept in browser storage             │ ──────────► │ concepts      │              │
│ 6. draws "slide 12" as a preview            │  + concept  │ checker → diagnosis →        │
│                                             │  IDs ONLY   │ concept → slide link         │
│                                             │ ◄────────── │ LLM hint (never slide text)  │
│                                             │ "show L3 S12"                              │
└─────────────────────────────────────────────┘             └──────────────────────────────┘
```

Why this keeps the slides local:

- The slides are opened by **JavaScript in the browser**, never through `st.file_uploader`, which would send the file to the server.
- Text extraction and matching happen in the browser. Only the result, a list of numbers and concept IDs, goes to Python.
- The preview is drawn in the browser from the PDF that is already there.
- The server never has slide text, so the LLM cannot get any either.

The connection between slides, tasks and mistakes is a **shared concept list**: a fixed set of SQL concepts (`GROUP_BY`, `HAVING`, `OUTER_JOIN`, …). Slides are matched to concepts, tasks are tagged with concepts, and the diagnosis labels mistakes with concepts.

Without slides, SITT works as it does today: tasks ordered by difficulty, and hints link to a short concept card instead of a slide.

---

## 2. Phases

| Phase | What | Needs slides? | Size |
|---|---|---|---|
| 0 | Decisions and checks | no | S |
| 1 | Concept list, task tagging, diagnosis labels | no | M |
| 2 | Test: does a browser component keep the PDF local? | any PDF | S |
| 3 | Slide matcher (browser) and safety check (Python) | yes, locally | M |
| 4 | Use it in the app: lecture setup, task picker, hint links, preview | yes, locally | M |
| 5 | Publish on Streamlit Community Cloud | no | S |
| 6 | Testing: team first, then students | yes, locally | M |

Phases 1 and 2 can run in parallel (different people).

---

### Phase 0: decisions and checks

- [ ] **Professor:** confirm that lecture and slide **numbers** may reach the server and appear in the app. (Titles and text never do.)
- [ ] **Professor / ethics:** test participants' SQL queries go to the LLM provider. Agree on a short consent note for testers.
- [ ] **Repository visibility:** the repo is on GitHub (`origin`). Decide whether it stays public. Community Cloud also works with a private repo; it asks for access when you connect it.
- [ ] **LLM for the deployed app:** Groq (`groq-gpt-oss`, already the default). Turn on **Zero Data Retention** in the Groq console. Ollama can't run on Streamlit Cloud.

### Phase 1: concept list, task tagging, diagnosis labels (no slides needed)

1. **Create `data/concepts.json`**, the single source of the concept list. Each concept has an ID, a short name, keyword patterns (English and German, because other courses may teach in German) and the text of its concept card:
   ```json
   {
     "id": "HAVING",
     "name": "Filtering groups with HAVING",
     "patterns": ["\\bHAVING\\b"],
     "title_words": ["having", "gruppen filtern"],
     "card": "WHERE filters rows before grouping; HAVING filters groups after grouping ..."
   }
   ```
   First version, about 25 concepts: `SELECT_BASICS`, `ALIASES`, `WHERE_FILTER`, `NULL_HANDLING`, `LIKE_PATTERN`, `IN_BETWEEN`, `ORDER_BY`, `LIMIT_TIES`, `DISTINCT`, `AGGREGATES`, `COUNT_DISTINCT`, `GROUP_BY`, `HAVING`, `INNER_JOIN`, `OUTER_JOIN`, `SELF_JOIN`, `SUBQUERY`, `CORRELATED_SUBQUERY`, `EXISTS`, `SET_OPERATIONS`, `CASE_WHEN`, `INTEGER_DIVISION`, `CTE`, `DML` (INSERT/UPDATE/DELETE), `DDL_KEYS` (CREATE TABLE, keys, constraints).
   Python reads this file, and it is also handed to the browser component, so both sides always use the same list.

2. **New module `src/sitt/concepts.py`:** loads the list and checks it (unique IDs, valid patterns). It also offers `card(concept_id)` and `is_known(concept_id)`.

3. **Tag the tasks.** Add a `Concepts` column to both workbooks (e.g. `GROUP_BY, HAVING`) and read it in [src/sitt/tasks.py](src/sitt/tasks.py) as `Task.concepts: tuple[str, ...]`. Loading fails clearly if a task uses an unknown ID.

4. **Coverage report** `scripts/concept_coverage.py`: number of tasks per concept and difficulty. Concepts with fewer than 3 tasks get new tasks written (own wording, existing databases, gold query checked by the checker). This is the main content work.

5. **Diagnosis labels.** Add `concept_id` to `Finding` in [src/sitt/diagnosis.py](src/sitt/diagnosis.py):
   - rule findings get their concept directly (aggregate in WHERE → `HAVING`, integer division → `INTEGER_DIVISION`, NULL comparison → `NULL_HANDLING`, LIMIT ties → `LIMIT_TIES`, COUNT without DISTINCT → `COUNT_DISTINCT`, …)
   - clause findings are mapped by clause (`GROUP BY` → `GROUP_BY`, `ORDER BY` → `ORDER_BY`, `JOIN x` with a different join type → `OUTER_JOIN`, …)

6. **Tests:** every task concept is known, every rule finding has a `concept_id`, and every concept has a card.

**Done when:** every task has concepts, the coverage report shows no concept without tasks, and the tests pass.

### Phase 2: test whether a browser component keeps the PDF local (do this early)

The installed Streamlit (1.67) has **`st.components.v2`**. It runs inline HTML/JS in the page with no build step, and sends values back to Python (`setStateValue` / `setTriggerValue`).

Build a throw-away page `scripts/spike_slides.py`:
- a component with a file picker (`<input type="file" accept=".pdf">`, handled in JS only)
- pdf.js loaded as a module from a CDN, pinned to an exact version
- it sends back **only the page count**, which Python displays

Check, and write down the results:
- [ ] Browser dev tools → **Network**, while opening a PDF: no request contains the file. The only requests are for the pdf.js code.
- [ ] After a Streamlit rerun (click another button), the component still has the PDF, or gets it back from browser storage (IndexedDB).
- [ ] It works in Chrome, Firefox and Edge, and on a Mac.
- [ ] The same checks on a test deployment on Streamlit Cloud (Phase 5 can be done this early).

**If it fails:** fall back to a packaged desktop app (stlite desktop), which runs the same design entirely on the laptop. Decide this before Phase 3.

### Phase 3: slide matcher (browser) and safety check (Python)

**In the browser** (`src/sitt/components/slides.js`):

1. **Lecture setup:** the student opens one PDF per lecture. Lectures are numbered by sorting the file names naturally ("L2" before "L10"). The student can change the order. **File names are never sent.**
2. **Text per slide** with pdf.js. The largest text near the top of a slide counts as its title.
3. **Matching:** for every slide and concept, a score = 3 × title matches + body matches. A concept counts as covered on a slide if the score reaches a threshold (tuned in Phase 6).
4. **Introducing slide:** for each concept, the first slide in lecture order where it is covered, preferring a title match. This is where hint links point to.
5. **Storage:** the PDFs and the result are kept in **IndexedDB** in the student's browser, so they don't have to open them again on every visit. There is a "Remove my slides" button.
6. **Sent to Python, and nothing else:**
   ```json
   {"lectures": [{"n": 1, "slides": 34}, {"n": 2, "slides": 41}],
    "hits": [[3, 12, "HAVING", 7], [3, 13, "HAVING", 2]]}
   ```
   (lecture, slide, concept ID, score). Slide text is only ever used inside the JS, never put into the page with `innerHTML`, and drawn only onto a `<canvas>`.

**In Python** (`src/sitt/slides.py`):

7. **`validate(payload)` checks everything the component sends**, and rejects anything that isn't exactly:
   - integers for lecture, slide and score, within sensible ranges
   - concept IDs that exist in the concept list
   - at most N lectures and N hits
   - no other keys and no other strings

   If the browser code were ever changed by mistake to send text, Python refuses it instead of storing it.
8. `SlideMap` (kept only in `st.session_state`, never written to disk or logs) with:
   - `covered_up_to(lecture) -> set[concept]`
   - `intro_slide(concept) -> (lecture, slide) | None`
   - `slides_for(task, lecture) -> slide range`
9. **Tests:** the validator rejects text, unknown IDs, wrong types and extra keys. `SlideMap` lookups and the fallbacks work.

### Phase 4: use it in the app ([scripts/app.py](scripts/app.py))

1. **Sidebar "My lecture slides":** the component (open, reorder, remove), a status line ("5 lectures, 182 slides, 21 concepts found"), and a fixed note: *"Your slides are read in your browser and are never uploaded."*
2. **"Up to lecture N"** selector, and a **"Practise lecture N"** filter. It shows the tasks whose concepts were all covered up to lecture N and that use at least one concept from lecture N, easiest first.
3. **Task label:** "Based on your Lecture 3, slides 10–14 (GROUP BY, HAVING)", with a button that opens a preview of the first of those slides.
4. **Hint link**, chosen by code after the hint is written, in this order:
   1. the `concept_id` of the first diagnosis finding → its introducing slide
   2. otherwise, the task's first concept → its introducing slide
   3. otherwise, the concept card (no slides, or the concept isn't in the student's slides)

   Shown as "📖 Lecture 3, slide 12: Filtering groups with HAVING", with a preview button. The LLM doesn't write the link, so it can't invent one.
5. **Preview:** Python sends `{"show": [3, 12]}` to the component, which draws that page from the local PDF.
6. **Strategies:** optional one-line note in the prompt, e.g. "A link to the slide that explains this will be shown below your hint." The prompt gets the concept name only, never slide text (the server doesn't have any).
7. **Safety test** (in `tests/`): no `st.file_uploader` anywhere in the app code. This guards against someone later adding a normal upload by accident.

**Done when:** with your own slides, locally, the whole loop works: open slides → practise lecture 3 → wrong query → hint with a correct slide link → preview.

### Phase 5: publish on Streamlit Community Cloud

1. **Prepare the repo**
   - `requirements.txt` at the root lists all runtime packages (it already does). Community Cloud installs from it.
   - Add a deployment switch: when the environment variable `SITT_DEPLOYED=1` is set, the app hides `ollama-*` and `offline` models and always uses the cloud model.
   - Make sure no slides or test PDFs are in the repo: `*.pdf` is already in [.gitignore](.gitignore). Also add `*.pptx` and `lectures/`.
   - Push to GitHub (`main`, or a `deploy` branch if you want testing to use a fixed version).
2. **Create the app** at share.streamlit.io: sign in with GitHub → *Create app* → repo `sitt-sql-tutor`, branch, main file `scripts/app.py`. Under *Advanced settings*, choose Python 3.11 or newer.
3. **Secrets** (in the app's *Settings → Secrets*, never in the repo):
   ```toml
   GROQ_API_KEY = "..."
   SITT_DEPLOYED = "1"
   ```
   Streamlit also makes top-level secrets available as environment variables, which `llm.py` already reads. Check this once after the first deploy.
4. **Who can open it:** set the app to private and invite testers by email. Or make it public for the student test.
5. **Check after deploying:**
   - [ ] repeat the Phase 2 network check on the deployed app with real slides: no PDF and no slide text in any request
   - [ ] a hint works with Groq
   - [ ] without opening slides, the app still works (concept cards)
6. **Good to know**
   - Every push to the branch redeploys automatically.
   - Apps go to sleep after some days without visitors and wake up when opened, which takes a short moment.
   - Groq's free tier has rate limits. Test with 3–4 people first, and use seminar credits or a paid key for a bigger test.

### Phase 6: testing with lecture slides

1. **Team, locally, then on the deployed app:** everyone opens their own course's slides.
2. **Tuning the matching:** each team member writes down, for their own slides, the correct introducing slide for about 15 concepts. This file stays on their laptop: add `lectures/` to `.gitignore` and keep it there. A small local script compares it with what the matcher found and prints only the scores: how many links point to the right slide, and how many are near it (±2 slides). Adjust patterns and the threshold until most links are right.
3. **A second course:** try slides from another class that teaches SQL, ideally in German, to check that it works beyond your own course.
4. **Student test:** consent note on the start page, then a short task such as "practise lectures 2–4". Afterwards, a short questionnaire: were the slide links helpful and correct, and did tasks feel related to the lectures?
5. **For the seminar paper:** link accuracy per course, hint ratings with and without slide links, and the questionnaire results.

---

## 3. Privacy checklist (go through before every student test)

- [ ] No `st.file_uploader` in the app (automatic test).
- [ ] The component sends only numbers and known concept IDs, and `validate()` rejects anything else (automatic test).
- [ ] Network tab on the deployed app: no PDF or slide text in any request.
- [ ] Slide data is kept only in `st.session_state` (numbers) and in the student's browser (PDFs). Nothing slide-related is written to disk or logs on the server.
- [ ] No slides, test PDFs or hand-made slide labels in the repository.
- [ ] Groq Zero Data Retention is on, and the consent note is shown.

## 4. Risks and fallbacks

| Risk | What we do |
|---|---|
| The component loses the PDF on reruns | Keep it in IndexedDB. If Phase 2 fails completely: stlite desktop app |
| Scanned slides, or SQL shown only as images | No text to read. The status line says "no text found in lecture X", and hints use concept cards |
| PowerPoint files | Ask students to export to PDF |
| Matching picks the wrong slide | Tune in Phase 6. Hints always say which concept the slide is about, so a wrong link is easy to spot |
| Too few tasks for some concepts | The coverage report shows it early (Phase 1). Write tasks for those concepts first |
| Groq rate limits during the test | Stagger testers, or use credits or a paid key |
