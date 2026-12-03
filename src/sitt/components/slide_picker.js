// "My lecture slides": opens the student's PDFs IN THE BROWSER and matches them to concepts.
//
// What this component sends to Python (setStateValue "slide_map") is ONLY the payload built by
// buildPayload() in slide_matcher.js: lecture/slide numbers and concept ids. PDFs, slide text,
// titles and file names never leave the browser. The PDFs are kept in the browser's own storage
// (IndexedDB) so the student doesn't have to open them again on every visit.
//
// Data from Python: {concepts: [...], show: [lecture, slide, n] | null, have: bool}
//   show = open this slide in the large viewer; n changes with every click, so clicking the same
//          slide again reopens it.
//   have = Python already holds a slide map in this session (otherwise we send it again).
//
// Students can choose PDFs, a ZIP of PDFs, or a whole folder. ZIPs are unpacked in the browser.

const PDFJS_URL = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.min.mjs";
const PDFJS_WORKER_URL = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.worker.min.mjs";
const JSZIP_URL = "https://cdnjs.cloudflare.com/ajax/libs/jszip/3.10.1/jszip.min.js";
const DB_NAME = "sitt-slides";
const DB_STORE = "files";

// State that survives Streamlit reruns (the page itself is not reloaded on a rerun).
const S = (window.__sittSlides ||= {
  files: null,      // [{name, data: ArrayBuffer}] in lecture order; null = not loaded yet
  docs: new Map(),  // name -> pdf.js document
  payload: null,    // last result of buildPayload
  sentKey: null,    // JSON of the payload last sent to Python
  status: "",
  warning: "",
  busy: false,
  pdfjs: null,
  setState: null,
  shownRequest: null, // "l:s:n" of the last viewer request from Python (opened once)
  conceptsKey: null,  // rules id Python sent last (changes when the concept list changes)
  matchedWith: null,  // conceptsKey the current payload was computed with
});

// ---------------------------------------------------------------- browser storage (IndexedDB)

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(DB_STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function dbLoad() {
  try {
    const db = await openDb();
    return await new Promise((resolve) => {
      const req = db.transaction(DB_STORE).objectStore(DB_STORE).get("lectures");
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => resolve([]);
    });
  } catch (e) {
    return []; // private window or storage blocked: works, just without remembering
  }
}

async function dbSave(files) {
  try {
    const db = await openDb();
    await new Promise((resolve) => {
      const tx = db.transaction(DB_STORE, "readwrite");
      tx.objectStore(DB_STORE).put(files, "lectures");
      tx.oncomplete = resolve;
      tx.onerror = resolve;
    });
  } catch (e) {
    /* storage blocked: nothing to do */
  }
}

// ---------------------------------------------------------------- reading PDFs (pdf.js)

async function pdfjs() {
  if (!S.pdfjs) {
    S.pdfjs = await import(PDFJS_URL);
    S.pdfjs.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
  }
  return S.pdfjs;
}

async function getDoc(file) {
  if (!S.docs.has(file.name)) {
    const lib = await pdfjs();
    // pdf.js takes ownership of the buffer it is given, so hand it a copy.
    S.docs.set(file.name, await lib.getDocument({ data: file.data.slice(0) }).promise);
  }
  return S.docs.get(file.name);
}

async function readLecture(file) {
  const doc = await getDoc(file);
  const pages = [];
  for (let p = 1; p <= doc.numPages; p++) {
    const page = await doc.getPage(p);
    const height = page.getViewport({ scale: 1 }).height;
    const content = await page.getTextContent();
    const items = content.items
      .filter((it) => typeof it.str === "string")
      .map((it) => ({ str: it.str, height: Math.abs(it.transform[3]) || it.height || 0, y: it.transform[5], eol: it.hasEOL }));
    const text = items.map((it) => it.str + (it.eol ? "\n" : " ")).join("");
    pages.push({ text, title: slideTitle(items, height) });
  }
  return { pages };
}

async function processAll(compiled) {
  S.busy = true;
  S.matchedWith = S.conceptsKey;
  S.warning = "";
  S.status = S.files.length ? "Reading your slides…" : "";
  render();
  try {
    const lectures = [];
    const empty = [];
    for (let i = 0; i < S.files.length; i++) {
      S.status = `Reading lecture ${i + 1} of ${S.files.length}…`;
      render();
      const lec = await readLecture(S.files[i]);
      if (!lec.pages.some((p) => p.text.trim())) empty.push(i + 1);
      lectures.push(lec);
    }
    S.payload = buildPayload(lectures, compiled, S.conceptsKey);
    const slides = S.payload.lectures.reduce((a, b) => a + b, 0);
    const concepts = new Set(S.payload.hits.map((h) => h[2])).size;
    S.status = S.files.length
      ? `${S.files.length} lecture${S.files.length === 1 ? "" : "s"}, ${slides} slides, ${concepts} SQL concepts found.`
      : "";
    if (empty.length) {
      S.warning = `No text found in lecture ${empty.join(", ")} (scanned slides?). Links can't point there.`;
    }
  } catch (e) {
    S.status = "";
    S.warning = "Could not read one of the PDFs. Is it a valid PDF file?";
    S.payload = buildPayload([], compiled, S.conceptsKey);
  }
  S.busy = false;
  send(true);
  render();
}

function send(force) {
  if (!S.payload || !S.setState) return;
  const key = JSON.stringify(S.payload);
  if (force || key !== S.sentKey) {
    S.sentKey = key;
    S.setState("slide_map", S.payload);
  }
}

// ---------------------------------------------------------------- user actions

function loadJsZip() {
  // JSZip is downloaded as code only; the ZIP itself is unpacked here in the browser.
  if (window.JSZip) return Promise.resolve(window.JSZip);
  return new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = JSZIP_URL;
    tag.onload = () => resolve(window.JSZip);
    tag.onerror = () => reject(new Error("JSZip could not be loaded"));
    document.head.append(tag);
  });
}

const isHidden = (path) => path.split("/").some((part) => part.startsWith(".") || part === "__MACOSX");

const MAX_ZIP_DEPTH = 3; // a ZIP inside a ZIP inside a ZIP is still opened

// PDFs inside a ZIP (data: ArrayBuffer), also from ZIPs inside it. Names keep the folder path.
async function pdfsFromZip(data, prefix = "", depth = 1) {
  const JSZip = await loadJsZip();
  const zip = await JSZip.loadAsync(data);
  const out = [];
  for (const entry of Object.values(zip.files)) {
    if (entry.dir || isHidden(entry.name)) continue;
    if (/\.pdf$/i.test(entry.name)) {
      out.push({ name: prefix + entry.name, data: await entry.async("arraybuffer") });
    } else if (/\.zip$/i.test(entry.name) && depth < MAX_ZIP_DEPTH) {
      const inner = await entry.async("arraybuffer");
      out.push(...(await pdfsFromZip(inner, prefix + entry.name.replace(/\.zip$/i, "") + "/", depth + 1)));
    }
  }
  return out;
}

// Files dropped on the slide area: PDFs, ZIPs and whole folders (read recursively).
async function filesFromDrop(dataTransfer) {
  const entries = [...(dataTransfer.items || [])]
    .map((item) => (item.webkitGetAsEntry ? item.webkitGetAsEntry() : null))
    .filter(Boolean);
  if (!entries.length) return [...(dataTransfer.files || [])];
  const out = [];
  const walk = async (entry, path) => {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      out.push({ file, path: path + file.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        for (const child of batch) await walk(child, path + entry.name + "/");
      }
    }
  };
  for (const entry of entries) await walk(entry, "");
  return out.map(({ file, path }) => Object.assign(file, { sittPath: path }));
}

async function addFiles(fileList, compiled) {
  const added = [];
  const broken = [];
  S.busy = true;
  S.warning = "";
  S.status = "Opening files…";
  render();
  for (const f of fileList) {
    // "Lectures/chapter1.pdf" when a folder was chosen or dropped
    const path = f.sittPath || f.webkitRelativePath || f.name;
    if (isHidden(path)) continue;
    try {
      if (/\.zip$/i.test(f.name)) added.push(...(await pdfsFromZip(await f.arrayBuffer())));
      else if (/\.pdf$/i.test(f.name)) added.push({ name: path, data: await f.arrayBuffer() });
    } catch (e) {
      broken.push(f.name); // e.g. a damaged ZIP: skip it, keep the others
    }
  }
  S.busy = false;
  if (broken.length) S.warning = `Could not open ${broken.join(", ")} (damaged or not a real ZIP/PDF?).`;
  if (!added.length) {
    S.warning ||= "No PDF files found. Choose PDFs, a ZIP of PDFs or a folder (export PowerPoint as PDF first).";
    S.status = "";
    render();
    return;
  }
  const names = new Set(added.map((f) => f.name));
  for (const n of names) S.docs.delete(n);
  S.files = [...S.files.filter((f) => !names.has(f.name)), ...added].sort(byFileName);
  await dbSave(S.files);
  await processAll(compiled);
  if (broken.length) {   // processAll starts with a clean warning; keep the note about the damaged file
    S.warning = [S.warning, `Could not open ${broken.join(", ")} (damaged or not a real ZIP/PDF?).`].filter(Boolean).join(" ");
    render();
  }
}

// Lecture order: by file name ("L2.pdf" before "L10.pdf"), whatever folder or ZIP it came from.
const baseName = (path) => path.split("/").pop();
const byFileName = (a, b) => naturalCompare(baseName(a.name), baseName(b.name)) || naturalCompare(a.name, b.name);

async function move(index, delta, compiled) {
  const j = index + delta;
  if (j < 0 || j >= S.files.length) return;
  [S.files[index], S.files[j]] = [S.files[j], S.files[index]];
  await dbSave(S.files);
  await processAll(compiled);
}

async function removeAll(compiled) {
  S.files = [];
  S.docs.clear();
  closeViewer();
  await dbSave([]);
  await processAll(compiled);
}

// ---------------------------------------------------------------- large slide viewer
// An overlay on top of the whole page, drawn from the local PDF. ← → to browse, Esc to close.

const V = (window.__sittViewer ||= { el: null, lecture: 0, slide: 0, pages: 0, token: 0 });

function viewerElement() {
  if (V.el && document.body.contains(V.el)) return V.el;
  const el = document.createElement("div");
  el.id = "sitt-viewer";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-modal", "true");
  el.style.cssText = "position:fixed;inset:0;z-index:1000000;background:rgba(10,12,16,.82);display:none;" +
    "align-items:center;justify-content:center;padding:24px;box-sizing:border-box;font-family:sans-serif";
  const panel = document.createElement("div");
  panel.style.cssText = "background:#fff;color:#11151c;border-radius:12px;padding:12px 14px 14px;" +
    "max-width:100%;max-height:100%;display:flex;flex-direction:column;gap:10px;box-shadow:0 10px 40px rgba(0,0,0,.4)";
  const head = document.createElement("div");
  head.style.cssText = "display:flex;align-items:center;gap:8px";
  const caption = document.createElement("strong");
  caption.className = "sitt-v-caption";
  caption.style.cssText = "flex:1;font-size:16px";
  const mk = (text, title, onClick) => {
    const b = document.createElement("button");
    b.textContent = text;
    b.title = title;
    b.style.cssText = "font-size:15px;min-width:40px;height:36px;border:1px solid #c9ccd3;background:#fff;" +
      "border-radius:8px;cursor:pointer;padding:0 10px";
    b.onclick = onClick;
    return b;
  };
  const prev = mk("‹ Previous", "Previous slide (←)", () => step(-1));
  prev.className = "sitt-v-prev";
  const next = mk("Next ›", "Next slide (→)", () => step(1));
  next.className = "sitt-v-next";
  const close = mk("✕", "Close (Esc)", closeViewer);
  head.append(caption, prev, next, close);
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "display:block;border:1px solid #e5e7eb;border-radius:6px";
  panel.append(head, canvas);
  el.append(panel);
  el.addEventListener("click", (e) => { if (e.target === el) closeViewer(); });
  document.addEventListener("keydown", (e) => {
    if (!V.el || V.el.style.display === "none") return;
    if (e.key === "Escape") closeViewer();
    else if (e.key === "ArrowLeft") step(-1);
    else if (e.key === "ArrowRight") step(1);
  });
  window.addEventListener("resize", () => { if (V.el && V.el.style.display !== "none") drawViewer(); });
  document.body.append(el);
  V.el = el;
  return el;
}

function closeViewer() {
  if (V.el) V.el.style.display = "none";
}

function step(delta) {
  const s = V.slide + delta;
  if (s >= 1 && s <= V.pages) {
    V.slide = s;
    drawViewer();
  }
}

async function openViewer(lecture, slide) {
  if (!S.files || !S.files[lecture - 1]) return;
  V.lecture = lecture;
  V.slide = slide;
  viewerElement().style.display = "flex";
  await drawViewer();
}

async function drawViewer() {
  const el = viewerElement();
  const token = ++V.token; // a newer draw request makes older ones stop
  const caption = el.querySelector(".sitt-v-caption");
  caption.textContent = `Lecture ${V.lecture}, slide ${V.slide}`;
  try {
    const doc = await getDoc(S.files[V.lecture - 1]);
    V.pages = doc.numPages;
    V.slide = Math.min(Math.max(V.slide, 1), V.pages);
    caption.textContent = `Lecture ${V.lecture}, slide ${V.slide} of ${V.pages}`;
    el.querySelector(".sitt-v-prev").disabled = V.slide <= 1;
    el.querySelector(".sitt-v-next").disabled = V.slide >= V.pages;
    const page = await doc.getPage(V.slide);
    if (token !== V.token) return;
    const base = page.getViewport({ scale: 1 });
    const fit = Math.min((window.innerWidth - 80) / base.width, (window.innerHeight - 140) / base.height);
    const ratio = window.devicePixelRatio || 1;
    const viewport = page.getViewport({ scale: fit * ratio });
    const canvas = el.querySelector("canvas");
    canvas.width = viewport.width;
    canvas.height = viewport.height;
    canvas.style.width = `${Math.floor(viewport.width / ratio)}px`;
    canvas.style.height = `${Math.floor(viewport.height / ratio)}px`;
    await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
  } catch (e) {
    caption.textContent = `Lecture ${V.lecture}, slide ${V.slide} could not be shown.`;
  }
}

// ---------------------------------------------------------------- UI

let ROOT = null;
let COMPILED = null;

function render() {
  if (!ROOT) return;
  const list = ROOT.querySelector(".sitt-list");
  list.replaceChildren();
  (S.files || []).forEach((f, i) => {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.className = "sitt-name";
    name.textContent = `Lecture ${i + 1}: ${f.name.split("/").pop()}`; // shown locally only, never sent
    name.title = f.name;
    const up = document.createElement("button");
    up.textContent = "↑";
    up.title = "Move up";
    up.disabled = S.busy || i === 0;
    up.onclick = () => move(i, -1, COMPILED);
    const down = document.createElement("button");
    down.textContent = "↓";
    down.title = "Move down";
    down.disabled = S.busy || i === S.files.length - 1;
    down.onclick = () => move(i, 1, COMPILED);
    li.append(name, up, down);
    list.append(li);
  });
  ROOT.querySelector(".sitt-status").textContent =
    S.files === null ? "Loading…" : S.status || "No slides opened yet.";
  const warn = ROOT.querySelector(".sitt-warning");
  warn.textContent = S.warning;
  warn.hidden = !S.warning;
  ROOT.querySelector(".sitt-remove").hidden = !(S.files && S.files.length);
  ROOT.querySelector(".sitt-remove").disabled = S.busy;
  ROOT.querySelectorAll(".sitt-open input").forEach((input) => (input.disabled = S.busy));
}

function buildRoot(parent) {
  let root = parent.querySelector(".sitt-root");
  if (root) return root;
  root = document.createElement("div");
  root.className = "sitt-root";
  root.innerHTML = `
    <div class="sitt-drop">
      <div class="sitt-buttons">
        <label class="sitt-open" title="Choose PDF files, or ZIP files (e.g. a zipped folder) with PDFs inside">📄 Upload files or a ZIP
          <input type="file" accept="application/pdf,.pdf,application/zip,.zip,application/x-zip-compressed" multiple hidden></label>
        <label class="sitt-open sitt-secondary" title="Choose a folder: all PDFs in it (and in ZIPs inside it) are used">📁 Upload a folder
          <input type="file" webkitdirectory directory multiple hidden></label>
      </div>
      <p class="sitt-hint">PDFs, a zipped folder, or a whole folder. You can also drag them here.</p>
    </div>
    <ol class="sitt-list"></ol>
    <p class="sitt-status"></p>
    <p class="sitt-warning" hidden></p>
    <button class="sitt-remove" hidden>Remove my slides</button>
    <p class="sitt-note">🔒 Your slides stay on your computer: they are read in this browser and never sent to the server.</p>`;
  parent.append(root);
  root.querySelectorAll(".sitt-open input").forEach((input) => {
    input.onchange = (e) => {
      const files = [...e.target.files];
      e.target.value = "";
      addFiles(files, COMPILED);
    };
  });
  root.querySelector(".sitt-remove").onclick = () => removeAll(COMPILED);
  // Drag and drop: PDFs, ZIPs or a whole folder onto the upload area.
  const drop = root.querySelector(".sitt-drop");
  drop.addEventListener("dragover", (e) => {
    e.preventDefault();
    drop.classList.add("sitt-drop-active");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("sitt-drop-active"));
  drop.addEventListener("drop", async (e) => {
    e.preventDefault();
    drop.classList.remove("sitt-drop-active");
    if (S.busy) return;
    addFiles(await filesFromDrop(e.dataTransfer), COMPILED);
  });
  return root;
}

export default function (component) {
  const { data, setStateValue, parentElement } = component;
  S.setState = setStateValue;
  COMPILED = compileConcepts((data && data.concepts) || []);
  S.conceptsKey = (data && data.rules) || "";
  ROOT = buildRoot(parentElement);

  if (S.files === null) {
    dbLoad().then((files) => {
      S.files = files;
      if (S.pendingShow) openViewer(...S.pendingShow);
      S.pendingShow = null;
      processAll(COMPILED);
    });
  } else if (!S.busy && S.matchedWith !== S.conceptsKey) {
    // The concept list changed (e.g. the app was updated and restarted while this tab stayed open):
    // match the slides again instead of re-sending results computed with the old rules.
    processAll(COMPILED);
  } else if (data && !data.have) {
    send(true); // Python lost the map (e.g. a new session): send it again
  }

  // Open the viewer once per request (each click sends a new number), not on every rerun.
  const show = data && data.show;
  if (Array.isArray(show)) {
    const key = show.join(":");
    if (S.shownRequest !== key) {
      S.shownRequest = key;
      if (S.files === null) S.pendingShow = [show[0], show[1]]; // files still loading: open afterwards
      else openViewer(show[0], show[1]);
    }
  }
  render();
}
