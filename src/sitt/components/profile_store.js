// Keeps the student's progress profile in this browser (localStorage), so it survives reloads.
// Invisible. Profile = {v: 1, id: random, nickname, events: [[kind, item, day, hints, seen], ...]}
// (no slide or sheet content, ever; Python checks every field, see sitt/progress.py).
//
// data: { have: bool, save: profile | null }
//   have  Python already has the profile for this session; otherwise it is (re)sent
//   save  the profile to store (written when it differs from what was stored last)
// Sends to Python: setStateValue("profile", stored profile) when Python doesn't have it yet.

const KEY = "sitt-profile-v1";

function newId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const hex = () => Math.floor(Math.random() * 0x10000).toString(16).padStart(4, "0");
  return `${hex()}${hex()}-${hex()}-4${hex().slice(1)}-${hex()}-${hex()}${hex()}${hex()}`;
}

function read() {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "null");
    if (raw && typeof raw === "object" && typeof raw.id === "string") return raw;
  } catch (e) {
    // private window or blocked storage: start a fresh profile (kept for this page only)
  }
  return null;
}

function write(profile) {
  try {
    localStorage.setItem(KEY, JSON.stringify(profile));
    return true;
  } catch (e) {
    return false;
  }
}

export default function (component) {
  const { data, setStateValue } = component;
  const d = data || {};
  const P = (window.__sittProfile ||= { lastWritten: null, sentFor: null });

  if (d.save && typeof d.save === "object") {
    const text = JSON.stringify(d.save);
    if (text !== P.lastWritten && write(d.save)) P.lastWritten = text;
  }

  if (!d.have) {
    let profile = read();
    if (!profile) {
      profile = { v: 1, id: newId(), nickname: "", events: [] };
      write(profile);
    }
    const text = JSON.stringify(profile);
    if (P.sentFor !== text) {   // send once per content, not on every rerun
      P.sentFor = text;
      setStateValue("profile", profile);
    }
  }
}
