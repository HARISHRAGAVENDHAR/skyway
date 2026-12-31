"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (s) => `<span class="badge ${esc(s)}">${esc(s)}</span>`;
const when = (s) => s ? new Date(s.replace(" ", "T")).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

let toastTimer;
function toast(text, error = false) {
  $("toast").textContent = text;
  $("toast").className = error ? "error" : "";
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, error ? 8000 : 4000);
}

/** JSON from the server. Throws an Error with a readable message for every kind of failure. */
async function api(url, body) {
  const options = body === undefined ? {} : body instanceof FormData ? { method: "POST", body }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let res;
  try { res = await fetch(url, options); } catch { throw new Error("Skyway is not running. Start it again, then reload this page."); }
  const data = await res.json().catch(() => ({}));
  if (Array.isArray(data.detail)) throw new Error(data.detail.map((d) => `${String(d.loc.at(-1)).replaceAll("_", " ")}: ${d.msg}`).join(". "));
  if (!res.ok || data.success === false) throw new Error(data.error || data.detail || `Error ${res.status}`);
  return data;
}

/** Run a task for a button: no double clicks, and problems are shown. Returns true if it worked. */
async function run(button, task) {
  if (button) button.disabled = true;
  try { await task(); return true; } catch (err) { toast(err.message, true); return false; } finally { if (button) button.disabled = false; }
}

/** Replace content only when it changed, so that nothing flickers or loses its place. */
function show(el, html) {
  if (el.dataset.html !== html) { el.dataset.html = html; el.innerHTML = html; }
}

/** Repeat while the page is visible. The next round starts only after the last one ended. */
function every(ms, task) {
  let timer, busy = false;
  const tick = async () => {
    if (busy) return;
    clearTimeout(timer);
    busy = true;
    try { if (!document.hidden) await task(); } catch { /* the top bar shows that the server is away */ }
    busy = false;
    timer = setTimeout(tick, ms);
  };
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  tick();
  return tick;
}

function pill(id, text, state) {
  $(id).textContent = text;
  $(id).className = "pill" + (state === undefined ? "" : state ? " on" : " off");
}

let autopilotOn = false;
const refreshStatus = every(5000, async () => {
  let s;
  try { s = await api("/api/status"); } catch (err) {
    $("alert").textContent = err.message; $("alert").hidden = false; return;
  }
  autopilotOn = s.autopilot;
  pill("autopilot-status", `Autopilot ${s.autopilot ? "ON" : "OFF"}`, s.autopilot || undefined);
  $("autopilot-status").setAttribute("aria-pressed", s.autopilot);
  pill("mail-status", { m365: "M365 connected", smtp: "SMTP set up" }[s.mail] || "No mail account", !!s.mail);
  pill("sent-status", `Sent ${s.sent_today}/${s.daily_cap}`);
  $("alert").textContent = s.alert;
  $("alert").hidden = !s.alert;
  document.dispatchEvent(new CustomEvent("status", { detail: s }));
});

async function refreshOllama(fresh = false) {
  const s = await api(`/api/settings/test-ollama?fresh=${fresh}`);
  pill("ollama-status", s.online ? "Ollama online" : "Ollama offline", s.online || undefined);
  $("ollama-status").title = s.error;
  return s;
}

$("autopilot-status").addEventListener("click", (e) => run(e.currentTarget, async () => {
  await api("/api/autopilot", { enabled: !autopilotOn });
  toast(autopilotOn ? "Autopilot is off. Nothing is sent by itself." : "Autopilot is on. It writes to new leads during business hours.");
  await refreshStatus();
}));
refreshOllama().catch(() => {});
