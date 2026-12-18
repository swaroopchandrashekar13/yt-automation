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

async function refresh() {
  let html;
  try {
    const r = await fetch("/panel/board"); if (!r.ok) throw 0; html = await r.text();
  } catch { const st = board.querySelector(".state"); if (st) st.textContent = "The studio isn't answering. Is it still running?"; shown = null; return; }
  if (html === shown) return;
  const open = [...board.querySelectorAll("details[open]")].map(d => d.id);
  const a = document.activeElement, row = a && board.contains(a) ? a.closest("details")?.id : null;
  const post = a?.dataset?.post, onSummary = a?.tagName === "SUMMARY";
  board.innerHTML = html; shown = html; times(board);
  open.forEach(id => { const d = document.getElementById(id); if (d) d.open = true; });
  if (post) board.querySelector(`[data-post="${CSS.escape(post)}"]`)?.focus();
  else if (row && onSummary) document.getElementById(row)?.querySelector("summary")?.focus();
}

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
document.querySelectorAll(".section").forEach(s => s.addEventListener("toggle", () => { if (s.open) load(s); }));

times(board);
setInterval(() => { if (!document.hidden) refresh(); }, 10000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
