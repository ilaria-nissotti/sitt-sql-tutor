// SQL editor with marks: a normal <textarea> on top of a "backdrop" that has the same text, font
// and wrapping. The backdrop's text is invisible; only the <mark> backgrounds behind the wrong parts
// show through the transparent textarea, so the marks sit exactly under the student's own text.
//
// data:  { value, marks: [[start, end, "①"], ...], marked_text, placeholder, height }
//   value        the text to show when the editor is created (a new key = a new editor)
//   marks        positions in marked_text (UTF-16 indices, like JavaScript strings)
//   marked_text  the query the marks belong to; marks are hidden as soon as the text differs
// Sends to Python: setStateValue("value", text) when the editor loses focus or on Ctrl/Cmd+Enter
// (like st.text_area), so clicking "Check answer" right after typing uses the new text.

function esc(text) {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function backdropHtml(text, marks) {
  let out = "";
  let pos = 0;
  for (const [start, end, symbol] of marks) {
    if (start < pos || end > text.length || start >= end) continue;
    out += esc(text.slice(pos, start));
    out += `<mark data-n="${esc(String(symbol || ""))}">${esc(text.slice(start, end))}</mark>`;
    pos = end;
  }
  // A trailing newline needs a character after it, or the backdrop is one line shorter.
  return out + esc(text.slice(pos)) + "​";
}

export default function (component) {
  const { data, setStateValue, parentElement } = component;
  const d = data || {};
  let root = parentElement.querySelector(".sql-root");
  if (!root) {
    root = document.createElement("div");
    root.className = "sql-root";
    root.innerHTML = `
      <div class="sql-label">Your query</div>
      <div class="sql-wrap">
        <div class="sql-backdrop" aria-hidden="true"></div>
        <textarea class="sql-input" spellcheck="false" autocomplete="off" autocorrect="off"
                  autocapitalize="off"></textarea>
      </div>
      <div class="sql-note" hidden></div>`;
    parentElement.append(root);
    const input = root.querySelector(".sql-input");
    input.value = d.value || "";
    root._sent = input.value;
    const send = () => {
      if (input.value !== root._sent) {
        root._sent = input.value;
        setStateValue("value", input.value);
      }
    };
    input.addEventListener("blur", send);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send();
    });
    input.addEventListener("input", () => root._draw());
    input.addEventListener("scroll", () => {
      root.querySelector(".sql-backdrop").scrollTop = input.scrollTop;
    });
  }
  root._data = d;
  root._draw = () => {
    const input = root.querySelector(".sql-input");
    const backdrop = root.querySelector(".sql-backdrop");
    const note = root.querySelector(".sql-note");
    const dd = root._data;
    const show = Array.isArray(dd.marks) && dd.marks.length > 0 && input.value === dd.marked_text;
    backdrop.innerHTML = backdropHtml(input.value, show ? dd.marks : []);
    backdrop.scrollTop = input.scrollTop;
    note.hidden = !show;
    note.textContent = show
      ? `${dd.marks.map((m) => m[2]).join(" ")} mark the parts that are not right yet. Ask for a hint to find out why.` +
        (dd.missing ? " Something is also missing." : "")
      : "";
  };
  const input = root.querySelector(".sql-input");
  input.placeholder = d.placeholder || "";
  root.querySelector(".sql-label").hidden = d.label === false;
  root.querySelector(".sql-wrap").style.height = `${d.height || 170}px`;
  root._draw();
}
