"use strict";
/* Anmeldeseite – bewusst eigenständig, damit vor der Anmeldung nichts vom Programm geladen wird. */
try { const t = localStorage.getItem("ub-theme"); if (t && t !== "auto") document.documentElement.dataset.theme = t; } catch (e) { /* egal */ }
const f = document.getElementById("f"), err = document.getElementById("err"), go = document.getElementById("go");
let timer = null;
function show(msg) { err.textContent = msg; err.classList.toggle("hidden", !msg); }
f.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (timer) return;
  show(""); go.disabled = true;
  try {
    const r = await fetch("/api/login", {
      method: "POST", headers: { "X-Requested-With": "ub", "Content-Type": "application/json" },
      body: JSON.stringify({ password: document.getElementById("pw").value, remember: document.getElementById("remember").checked }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok) { location.href = "/"; return; }
    show(d.error || "Anmeldung fehlgeschlagen.");
    if (r.status === 429 && d.retry) {
      let left = d.retry;
      timer = setInterval(() => {
        left -= 1;
        if (left <= 0) { clearInterval(timer); timer = null; go.disabled = false; show(""); }
        else show("Zu viele Versuche. Bitte in " + left + " Sekunden erneut versuchen.");
      }, 1000);
      return;
    }
    document.getElementById("pw").select();
  } catch (x) { show("Server nicht erreichbar."); }
  go.disabled = timer != null;
});
