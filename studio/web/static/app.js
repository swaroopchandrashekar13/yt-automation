const $ = (s, el = document) => el.querySelector(s);
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), 3200); }
async function api(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  let data = {}; try { data = await r.json(); } catch (e) {}
  return { ok: r.ok && data.ok !== false, data };
}
async function generate(pid, btn) {
  if (btn) btn.disabled = true;
  const { ok, data } = await api(`/api/projects/${pid}/generate`);
  if (!ok) {
    const first = (data.issues || []).find(i => i.level === "error");
    toast(first ? `Fix first: ${first.scene ? "scene " + first.scene + ": " : ""}${first.message}` : (data.error || "Couldn't start"));
    if (btn) btn.disabled = false; return;
  }
  toast("Started. You can leave this page; it keeps going.");
  watch(pid);
}
function watch(pid) {
  const tick = async () => {
    const r = await fetch(`/api/projects/${pid}/status`); if (!r.ok) return;
    const s = await r.json();
    document.querySelectorAll(`[data-pid="${pid}"]`).forEach(el => {
      const bar = $(".bar > i", el), note = $(".progress-note", el), badge = $(".badge", el);
      if (badge) { badge.textContent = s.status_label; badge.className = `badge t-${s.tone}`; }
      if (s.job && s.status === "generating") {
        el.classList.add("running");
        if (bar) bar.style.width = Math.round((s.job.progress || 0) * 100) + "%";
        if (note) note.textContent = s.stage_label + "…";
      }
    });
    const log = $("#log"); if (log && s.job) { log.textContent = s.job.log || ""; log.scrollTop = log.scrollHeight; }
    const steps = document.querySelectorAll(".steps li");
    if (steps.length && s.job) {
      let hit = false;
      steps.forEach(li => { const now = li.dataset.stage === s.job.stage; li.className = now ? "now" : (hit ? "" : "done"); if (now) hit = true;
        $(".ic", li).textContent = now ? "◉" : (li.className === "done" ? "✓" : "○"); });
    }
    if (s.status === "generating") setTimeout(tick, 1500);
    else if (document.body.dataset.watching === pid || document.querySelector(`[data-pid="${pid}"].running`)) location.reload();
  };
  document.body.dataset.watching = pid; tick();
}
async function storyboard(pid, btn) {
  btn.disabled = true; const label = btn.textContent; btn.textContent = "Drawing scenes…";
  const { ok, data } = await api(`/api/projects/${pid}/storyboard`);
  btn.disabled = false; btn.textContent = label;
  if (!ok) { toast(data.error || "Couldn't draw the scenes"); return; }
  const box = $("#frames"); box.innerHTML = data.frames.map(f => `<img src="${f}?t=${Date.now()}">`).join("");
  $("#frames-panel").hidden = false; $("#frames-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
}
async function review(pid, decision) {
  const note = $("#note") ? $("#note").value : "";
  if (decision === "reject" && !confirm("Reject this video? You can still edit and regenerate it later.")) return;
  const { ok, data } = await api(`/api/projects/${pid}/review`, { decision, note });
  if (!ok) { toast(data.error || "Couldn't save that"); return; }
  location.reload();
}
async function publish(pid) {
  const { data } = await api(`/api/projects/${pid}/publish`);
  toast(data.error || "Done");
}
