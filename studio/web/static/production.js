// The board (numbers and video rows) is fetched again every few seconds. Sections load when they're opened.
const board = document.getElementById("board");
let shown = null;

function toast(text) {
  const t = document.getElementById("toast");
  t.textContent = text; t.classList.add("on");
  clearTimeout(t.timer); t.timer = setTimeout(() => t.classList.remove("on"), 5000);
}

// "today 18:30", "Tue 09:05", "12 Jan 09:05", in this device's time
function times(root) {
  for (const el of root.querySelectorAll("time[data-t]")) {
    const d = new Date(el.dataset.t); if (isNaN(d)) continue;
    const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
    const clock = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const day = days === 0 ? "today" : days === 1 ? "tomorrow" : days === -1 ? "yesterday"
      : d.toLocaleDateString([], Math.abs(days) < 7 ? { weekday: "short" } : { day: "numeric", month: "short" });
    el.textContent = `${day} ${clock}`; el.dateTime = el.dataset.t;
  }
}

// Only the parts marked data-part are swapped on a refresh, so the filter bar keeps what was picked and typed.
async function refresh() {
  let html;
  try {
    const r = await fetch("/panel/board"); if (!r.ok) throw 0; html = await r.text();
  } catch { const st = board.querySelector(".state"); if (st) st.textContent = "The studio isn't answering. Is it still running?"; shown = null; return; }
  if (html === shown) return;
  const open = [...board.querySelectorAll("details[open]")].map(d => d.id);
  const a = document.activeElement, inBoard = a && board.contains(a);
  const row = inBoard ? a.closest("details")?.id : null;
  const post = inBoard ? a.dataset?.post : null, onSummary = a?.tagName === "SUMMARY";
  const keep = inBoard && a.closest("[data-part]") ? null : a;
  // what's been typed or picked in a tick form survives the refresh
  const typed = [...board.querySelectorAll("[data-keep]")].filter(f => f.id && f.value !== (f.tagName === "SELECT"
    ? [...f.options].find(o => o.defaultSelected)?.value ?? f.options[0]?.value : f.defaultValue)).map(f => [f.id, f.value]);
  const focusId = inBoard && a.id && a.closest("[data-part]") ? a.id : null;
  const next = new DOMParser().parseFromString(`<div>${html}</div>`, "text/html").body.firstChild;
  for (const part of next.querySelectorAll("[data-part]")) {
    const old = board.querySelector(`[data-part="${part.dataset.part}"]`);
    if (old) old.replaceWith(part);
  }
  shown = html; times(board);
  open.forEach(id => { const d = document.getElementById(id); if (d) d.open = true; });
  typed.forEach(([id, value]) => { const f = document.getElementById(id); if (f) f.value = value; });
  apply();
  if (focusId && document.getElementById(focusId)) document.getElementById(focusId).focus();
  else if (keep && keep !== document.activeElement && board.contains(keep)) keep.focus();
  else if (post) board.querySelector(`[data-post="${CSS.escape(post)}"]`)?.focus();
  else if (row && onSummary) document.getElementById(row)?.querySelector("summary")?.focus();
}

// Filters: status chips, channel, stage and a title search. "All videos" leaves out topics that haven't started,
// because those are a pool rather than videos. The picks live in the address (#channel=hard-light&state=review).
const filter = { state: "all", channel: "", stage: "", q: "" };
const STATES = ["all", "in_production", "upload", "review", "youtube", "failed", "idle", "queued"];
function fromHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  filter.state = STATES.includes(h.get("state")) ? h.get("state") : "all";
  filter.channel = h.get("channel") || ""; filter.stage = h.get("stage") || ""; filter.q = h.get("q") || "";
}
function toHash() {
  const h = new URLSearchParams();
  for (const [k, v] of Object.entries(filter)) if (v && !(k === "state" && v === "all")) h.set(k, v);
  const s = h.toString();
  try { history.replaceState(null, "", s ? "#" + s : location.pathname + location.search); } catch { /* the address just doesn't follow */ }
}
const matchState = (d, state) => state === "all" ? d.dataset.state !== "queued"
  : state === "youtube" ? d.dataset.youtube === "yes" : d.dataset.state === state;
function apply() {
  const rows = [...board.querySelectorAll("details.video")];
  const q = filter.q.trim().toLowerCase();
  const others = d => (!filter.channel || d.dataset.channel === filter.channel)
    && (!filter.stage || d.dataset.stage === filter.stage) && (!q || d.dataset.title.includes(q));
  let n = 0;
  for (const d of rows) { const on = others(d) && matchState(d, filter.state); d.hidden = !on; if (on) n++; }
  for (const c of board.querySelectorAll(".chip[data-state]")) {
    const st = c.dataset.state, count = rows.filter(d => others(d) && matchState(d, st)).length;
    c.querySelector(".n").textContent = count; c.setAttribute("aria-pressed", String(st === filter.state));
    c.hidden = count === 0 && st !== "all" && st !== filter.state;
  }
  for (const b of board.querySelectorAll("[data-set-state]")) b.setAttribute("aria-pressed", String(b.dataset.setState === filter.state));
  for (const b of board.querySelectorAll("[data-set-channel]")) b.setAttribute("aria-pressed", String(b.dataset.setChannel === filter.channel));
  for (const f of board.querySelectorAll("[data-filter]")) if (f !== document.activeElement && f.value !== filter[f.dataset.filter]) f.value = filter[f.dataset.filter];
  const narrowed = filter.state !== "all" || filter.channel || filter.stage || q;
  board.querySelectorAll("[data-clear]").forEach(b => { b.hidden = !narrowed; });
  const all = rows.filter(d => matchState(d, "all")).length;
  const shownLine = board.querySelector("[data-shown]");
  if (shownLine) shownLine.textContent = narrowed ? `Showing ${n} of ${rows.length}` : `${all} video${all === 1 ? "" : "s"}`;
  const empty = board.querySelector("[data-empty]"), none = board.querySelector("[data-none]");
  if (empty) empty.hidden = n > 0 || (!narrowed && !!none);
}
function set(changes) { Object.assign(filter, changes); toHash(); apply(); }

// The full list is folded until it's wanted: picking videos from above opens it and brings it into view.
function showList(scroll) {
  const list = document.getElementById("all-videos"); if (!list) return;
  list.open = true;
  if (scroll) list.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
}
board.addEventListener("click", e => {
  const s = e.target.closest("[data-set-state], .chip[data-state]");
  if (s) {
    const st = s.dataset.setState || s.dataset.state, off = filter.state === st && s.dataset.setState;
    set({ state: off ? "all" : st }); if (s.dataset.setState && !off) showList(true); return;
  }
  const c = e.target.closest("[data-set-channel]");
  if (c) {
    const off = filter.channel === c.dataset.setChannel;
    set({ channel: off ? "" : c.dataset.setChannel }); if (!off) showList(true); return;
  }
  if (e.target.closest("[data-clear]")) { set({ state: "all", channel: "", stage: "", q: "" }); board.querySelector('.chip[data-state="all"]')?.focus(); }
});
board.addEventListener("input", e => { const f = e.target.closest("[data-filter]"); if (f) set({ [f.dataset.filter]: f.value }); });
const narrowed = () => filter.state !== "all" || filter.channel || filter.stage || filter.q;
window.addEventListener("hashchange", () => { fromHash(); apply(); if (narrowed()) showList(false); });

async function load(section) {
  const box = section.querySelector(".content");
  const inner = [...box.querySelectorAll("details")].map(d => d.open);
  try {
    const r = await fetch("/panel/" + section.dataset.panel); if (!r.ok) throw 0;
    box.innerHTML = await r.text(); times(box);
    const now = box.querySelectorAll("details"); if (now.length === inner.length) now.forEach((d, i) => { d.open = inner[i]; });
  } catch { box.textContent = "This couldn't be loaded. Is the studio still running?"; }
}
const reload = () => document.querySelectorAll(".section[open]").forEach(load);

async function send(url, body) {
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) { toast(data.error || "That didn't work."); return false; }
    return true;
  } catch { toast("The studio isn't answering. Is it still running?"); return false; }
}

document.addEventListener("click", async e => {
  const b = e.target.closest("[data-post]"); if (!b) return;
  if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
  b.disabled = true;
  await send(b.dataset.post, b.dataset.body ? JSON.parse(b.dataset.body) : null);
  b.disabled = false; shown = null;
  await refresh(); reload();
});
document.addEventListener("submit", async e => {
  if (!e.target.matches("[data-add]")) return;
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  if (await send("/api/queue", body)) { toast("Topic added. It goes ahead of the pool."); await refresh(); reload(); }
});
// A tick on the To upload list, or a link added later
document.addEventListener("submit", async e => {
  if (!e.target.matches("[data-tick]")) return;
  e.preventDefault();
  const form = e.target, button = form.querySelector("button[type=submit]");
  const body = Object.fromEntries(new FormData(form));
  button.disabled = true;
  const done = await send("/api/hand-uploads", body);
  button.disabled = false;
  if (!done) return;
  form.querySelectorAll("[data-keep]").forEach(f => { f.value = f.tagName === "SELECT" ? f.options[0].value : ""; });
  toast(body.video ? "Marked as uploaded, with its link." : "Marked as uploaded. You can add its link any time.");
  shown = null; await refresh();
});
board.addEventListener("click", async e => {
  const c = e.target.closest("[data-copy]");
  if (c) {
    const f = document.getElementById(c.dataset.copy); if (!f) return;
    try { await navigator.clipboard.writeText(f.value); toast("Copied"); } catch { f.select(); toast("Selected. Press Ctrl+C to copy."); }
    return;
  }
  const o = e.target.closest("[data-open]");
  if (o) {
    const d = document.getElementById(o.dataset.open); if (!d) return;
    e.preventDefault(); d.open = true; d.scrollIntoView({ behavior: "smooth", block: "start" }); d.querySelector("summary")?.focus();
  }
});
document.querySelectorAll(".section").forEach(s => s.addEventListener("toggle", () => { if (s.open) load(s); }));

fromHash(); apply(); times(board); if (narrowed()) showList(false);
setInterval(() => { if (!document.hidden) refresh(); }, 10000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
