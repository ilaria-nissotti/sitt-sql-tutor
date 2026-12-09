// Keeps the topics and goals for next session from the student's last "Wrap up" in this browser
// (localStorage), so Sitti can show it in the welcome window of the next visit. Invisible.
// Only in this browser: never sent to the shared database.
//
// data: { save: {next, topics: [unit ids], day} | null }   the review to store (written when it changed)
// Sends to Python once per page load: setStateValue("review", the review stored BEFORE this visit, or {}).

const KEY = "sitt-review-v1";

function read() {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "null");
    if (raw && typeof raw === "object") return raw;
  } catch (e) {
    // private window or blocked storage: nothing stored
  }
  return {};
}

export default function (component) {
  const { data, setStateValue } = component;
  const R = (window.__sittReview ||= { sent: false, lastWritten: null });

  if (!R.sent) {               // first: what was stored before this visit
    R.sent = true;
    setStateValue("review", read());
  }

  const save = data && data.save;
  if (save && typeof save === "object") {
    const text = JSON.stringify(save);
    if (text !== R.lastWritten) {
      try {
        localStorage.setItem(KEY, text);
        R.lastWritten = text;
      } catch (e) {
        // storage blocked: the review is kept for this visit only
      }
    }
  }
}
