"use strict";
/* Unraid Backup Manager – Frontend (vanilla JS, keine externen Abhängigkeiten, läuft offline) */

const $ = (s, r = document) => r.querySelector(s);
// replaceChildren kennt weder Listen noch null – hier einmal für die ganze Oberfläche behoben
const _replaceChildren = Element.prototype.replaceChildren;
Element.prototype.replaceChildren = function (...kids) { return _replaceChildren.apply(this, kids.flat(Infinity).filter((k) => k != null && k !== false)); };
const _append = Element.prototype.append;
Element.prototype.append = function (...kids) { return _append.apply(this, kids.flat(Infinity).filter((k) => k != null && k !== false)); };
const h = (tag, props, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v;       // nur für statische, eigene Strings
    else if (v === true) el.setAttribute(k, "");
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : String(kid));
  return el;
};

async function api(method, path, body) {
  const r = await fetch("/api/" + path, {
    method, headers: { "X-Requested-With": "ub", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && data.login) { location.reload(); throw new Error("Sitzung abgelaufen – bitte neu anmelden."); }
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
const get = (p) => api("GET", p);

function toast(msg, bad) {
  const t = h("div", { class: "toast" + (bad ? " bad" : "") }, msg);
  $("#toasts").append(t);
  setTimeout(() => t.remove(), 4500);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

const fmtBytes = (n) => {
  if (n == null) return "…";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0; n = +n;
  while (n >= 1024 && i < 4) { n /= 1024; i++; }
  return (i ? n.toFixed(1) : n.toFixed(0)) + " " + u[i];
};
const fmtDate = (s) => s ? new Date(s).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" }) : "–";
const fmtAgo = (s) => {
  const m = (Date.now() - new Date(s)) / 60000;
  if (m < 1) return "gerade eben";
  if (m < 60) return `vor ${Math.round(m)} Min.`;
  if (m < 1440) return `vor ${Math.round(m / 60)} Std.`;
  const t = Math.round(m / 1440);
  return `vor ${t} Tag${t === 1 ? "" : "en"}`;
};

const ICONS = {
  home: '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  save: '<path d="M12 3v12m0 0l-4-4m4 4l4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
  restore: '<path d="M12 21V9m0 0l-4 4m4-4l4 4M4 7V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  alert: '<path d="M12 9v4m0 4h.01M10.3 3.9L2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  stack: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5M3 17.5l9 5 9-5"/>',
  hdd: '<path d="M3 14l2.5-8A2 2 0 0 1 7.4 4.5h9.2a2 2 0 0 1 1.9 1.5L21 14"/><rect x="3" y="14" width="18" height="6" rx="2"/><path d="M7 17h.01"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4l1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4m11.4-11.4l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/>',
  auto: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/>',
  disk: '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="8" cy="15" r="1"/><path d="M12 15h6"/>',
  book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 21V5"/>',
  out: '<path d="M9 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h4"/><path d="M16 8l4 4-4 4M20 12H9"/>',
  power: '<path d="M12 3v9"/><path d="M6.6 6.6a8 8 0 1 0 10.8 0"/>',
  again: '<path d="M20 11a8 8 0 1 0-2.3 6.3"/><path d="M20 4v7h-7"/>',
  chev: '<path d="M15 6l-6 6 6 6"/>',
  list: '<path d="M5 4h14v16H5z"/><path d="M9 9h6M9 13h6M9 17h3"/>',
};
const icon = (n) => h("span", { html: `<svg viewBox="0 0 24 24">${ICONS[n]}</svg>` }).firstChild;

const THEME_KEY = "ub-theme";
const getTheme = () => { try { return localStorage.getItem(THEME_KEY) || "auto"; } catch (e) { return "auto"; } };
function setTheme(t) {
  try { localStorage.setItem(THEME_KEY, t); } catch (e) { /* privater Modus */ }
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  renderFoot();
}
if (getTheme() !== "auto") document.documentElement.dataset.theme = getTheme();
const slim = () => { try { return localStorage.getItem("ub-slim") === "1"; } catch (e) { return false; } };
function setSlim(v) {
  try { localStorage.setItem("ub-slim", v ? "1" : "0"); } catch (e) { /* privater Modus */ }
  document.querySelector(".shell").classList.toggle("slim", v); renderNav();
}
if (slim()) document.querySelector(".shell").classList.add("slim");
function renderFoot() {
  const t = getTheme(), foot = $("#side-foot");
  if (!foot) return;
  foot.replaceChildren(
    h("div", { class: "mode" }, h("span", { class: "dot" }), S.status?.mode === "rescue" ? "Rescue-System (USB-Boot)" : "Docker-Modus"),
    S.status?.auth ? h("button", { class: "btn sm", title: "Abmelden", style: "width:100%;justify-content:center;margin-bottom:10px;gap:8px", onclick: async () => {
      try { await api("POST", "logout"); } catch (e) { /* trotzdem neu laden */ }
      location.replace("/");
    } }, icon("out"), h("span", {}, "Abmelden")) : null,
    S.status?.mode === "rescue" ? h("div", { class: "powerbtns" },
      h("button", { class: "btn sm", title: "Neu starten", "aria-label": "Neu starten", onclick: () => askPower("reboot") }, icon("again"), h("span", {}, "Neu starten")),
      h("button", { class: "btn sm", title: "Ausschalten", "aria-label": "Ausschalten", onclick: () => askPower("poweroff") }, icon("power"), h("span", {}, "Ausschalten"))) : null,
    h("button", { class: "collapse", title: slim() ? "Seitenleiste ausklappen" : "Seitenleiste einklappen", onclick: () => setSlim(!slim()) }, icon("chev"), h("span", {}, "Einklappen")),
    h("div", { class: "theme", role: "group", "aria-label": "Erscheinungsbild" },
      [["auto", "auto", "Automatisch"], ["light", "sun", "Hell"], ["dark", "moon", "Dunkel"]].map(([v, ic, label]) =>
        h("button", { class: t === v ? "on" : "", title: label, "aria-label": label, onclick: () => setTheme(v) }, icon(ic)))));
}

// Rescue-System beenden: erst nachfragen, dann eine Schlussseite zeigen (der Server ist danach weg)
function askPower(action) {
  const off = action === "poweroff", word = off ? "Ausschalten" : "Neu starten";
  modal((box, close) => {
    if (S.job?.state === "running") {
      box.append(h("h2", {}, "Es läuft noch ein Auftrag"),
        h("p", { class: "muted" }, `„${S.job.title}“ ist noch nicht fertig. Warte bis zum Ende oder brich den Auftrag unten in der Leiste ab.`),
        h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn primary", onclick: close }, "Verstanden")));
      return;
    }
    box.append(h("h2", {}, off ? "Server ausschalten?" : "Server neu starten?"),
      h("p", { class: "muted" }, off ? "Eingebundene Laufwerke werden vorher sauber gelöst." : "Eingebundene Laufwerke werden vorher sauber gelöst. Danach startet der Server vom eingestellten Boot-Medium. Soll Unraid starten, zieh den Rescue-Stick ab, sobald der Bildschirm schwarz wird."),
      h("p", { class: "muted" }, "Die hier eingetragenen Ziele und Passwörter vergisst das Rescue-System dabei. Deine Backups und alles Wiederhergestellte bleiben erhalten."),
      h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
        h("button", { class: "btn primary", onclick: async () => {
          const show = (title, text, spin) => {
            const back = h("div", { class: "bye" }, spin ? h("div", { class: "spin" }) : icon(off ? "power" : "again"), h("h1", {}, title), h("p", { class: "muted" }, text));
            $("#modal-root").replaceChildren(back);
          };
          show("Daten werden fertig geschrieben …", "Bitte den Stick noch nicht abziehen. Nach einer großen Wiederherstellung kann das einige Minuten dauern.", true);
          try { await api("POST", "power", { action, confirm: true }); } catch (e) { close(); toast(e.message, true); return; }
          S.leaving = true;
          show(off ? "Der Server schaltet sich aus" : "Der Server startet neu", off ? "Sobald er aus ist, kannst du den Rescue-Stick abziehen." : "Soll Unraid starten, zieh den Rescue-Stick ab, sobald der Bildschirm schwarz wird.");
        } }, word)));
  });
}

const MANIFESTS = new Map();                 // Backup-Name -> Manifest (ein Lauf ändert sich nie)
async function manifestOf(name) {
  if (!MANIFESTS.has(name)) MANIFESTS.set(name, await get("backup?name=" + encodeURIComponent(name)));
  return MANIFESTS.get(name);
}
// Gesicherte Ordner eines Elements als Container-/VM-Namen; unbekannte Ordner behalten ihren Ordnernamen
function namesIn(m, id, src) {
  const it = (m.items || []).find((i) => i.id === id);
  const dirs = (it && (it.include || it.dirs)) || [];
  const cat = (id === "appdata" ? src.containers : id === "domains" ? src.vms : null) || [];
  const have = new Set(dirs), used = new Set(), out = [];
  for (const c of cat) {
    const hit = (c.dirs || []).filter((d) => have.has(d));
    if (hit.length) { hit.forEach((d) => used.add(d)); out.push({ name: c.name, icon: c.icon || "" }); }
  }
  for (const d of dirs) if (!used.has(d)) out.push({ name: d, icon: "" });
  return out.sort((a, b) => a.name.localeCompare(b.name, "de", { sensitivity: "base" }));
}
function nameChips(list, max) {
  const more = max && list.length > max ? list.length - max : 0;
  return h("div", { class: "chips names", title: more ? list.map((x) => x.name).join(", ") : "" },
    (more ? list.slice(0, max) : list).map((x) => h("span", { class: "chip" }, x.icon ? h("img", { src: x.icon, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (e) => { e.target.remove(); } }) : null, x.name)),
    more ? h("span", { class: "chip muted" }, `+${more} weitere`) : null);
}
const RW = { step: 0, item: null, run: null, mode: "all", picks: new Set(), dir: "", dest: "orig", target: "", conflict: "rename", legacy: false, showAll: false, tsel: "", m: null, mName: null };
const S = { bulk: null, last: null, status: null, config: null, route: "dashboard", job: null, logNext: 0, logLines: [], jobOpen: false, dismissed: null, sel: null };

const ROUTES = [
  ["dashboard", "Übersicht", "home"],
  ["backup", "Sichern", "save"],
  ["restore", "Wiederherstellen", "restore"],
  ["log", "Protokoll", "list"],
  ["settings", "Einstellungen", "gear"],
  ["disks", "Laufwerke", "disk", "rescue"],
  ["guide", "Hilfe & Notfall", "book"],
];

/* ---------------------------------------------------------------- shell */
function renderNav() {
  const nav = $("#nav");
  nav.replaceChildren();
  for (const [id, label, ic, only] of ROUTES) {
    if (only && S.status?.mode !== only) continue;
    nav.append(h("a", { class: S.route === id ? "on" : "", title: label, onclick: () => go(id) }, icon(ic), h("span", {}, label)));
  }
  if (S.status) {
    $("#brand-host").textContent = S.status.hostname + (S.status.unraid_version ? " · Unraid " + S.status.unraid_version : "");
    renderFoot();
  }
}
function leaveOk() {
  if (S.route === "settings" && S.dirty && S.dirty()) {
    if (!confirm("Es gibt ungespeicherte Änderungen in den Einstellungen. Trotzdem verlassen?")) return false;
  }
  S.dirty = null; return true;
}
function go(r) { if (!leaveOk()) return; S.bulk = null; S.route = r; location.hash = r; render(); }
window.addEventListener("beforeunload", (e) => { if (S.route === "settings" && S.dirty && S.dirty()) { e.preventDefault(); e.returnValue = ""; } });
const SETUP_SKIP = "ub-setup-skipped";
const needsSetup = () => !!S.status && S.status.mode !== "rescue" && !S.status.backups && !S.status.emergency_key
  && !(() => { try { return localStorage.getItem(SETUP_SKIP); } catch (e) { return false; } })();
async function render() {
  if (S.route === "dashboard" && needsSetup()) { S.route = "setup"; location.hash = "setup"; }
  document.body.classList.toggle("bare", S.route === "setup");
  renderNav();
  const view = $("#view");
  const page = PAGES[S.route] || PAGES.dashboard;
  try { view.replaceChildren(await page()); } catch (e) { view.replaceChildren(h("div", { class: "notice bad" }, e.message)); }
}

/* ---------------------------------------------------------------- job bar */
async function pollJob() {
  if (S.leaving) return;                      // Rescue-System fährt herunter
  try {
    const j = await get("job?since=" + S.logNext);
    const prevState = S.job?.state, prevId = S.job?.id;
    if (j.state === "idle") { S.job = null; }
    else {
      if (j.id !== prevId) { S.logLines = []; S.logNext = 0; }
      S.logLines.push(...j.log); S.logNext = j.next;
      S.job = j;
    }
    if (prevState === "running" && S.job && S.job.state !== "running") {
      toast(S.job.state === "done" ? "Fertig ✔" : S.job.state === "cancelled" ? "Abgebrochen" : "Fehler: " + S.job.error, S.job.state === "error");
      S.status = await get("status");
      if (["dashboard", "restore", "backup"].includes(S.route)) render();
    }
    renderJob();
  } catch (e) { /* Server kurz weg */ }
}
const fmtDur = (sec) => {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec} Sek.`;
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} Min.`;
  return `${Math.floor(m / 60)} Std. ${m % 60} Min.`;
};
function renderJob() {
  const bar = $("#jobbar");
  const j = S.job;
  if (!j || (j.state !== "running" && S.dismissed === j.id)) { bar.classList.add("hidden"); return; }
  bar.classList.remove("hidden");
  const running = j.state === "running";
  const pill = { running: "", done: "ok", error: "bad", cancelled: "warn" }[j.state];
  const label = { running: "läuft", done: "fertig", error: "Fehler", cancelled: "abgebrochen" }[j.state];
  const pct = j.state === "done" ? 100 : j.progress;
  const elapsed = ((j.finished || Date.now() / 1000) - j.started);
  const stats = [];
  if (j.bytes_total) stats.push(h("span", {}, h("b", {}, fmtBytes(j.bytes_done)), " von " + fmtBytes(j.bytes_total)));
  if (running && j.speed > 0) stats.push(h("span", {}, fmtBytes(j.speed) + "/s"));
  if (running && j.eta != null) stats.push(h("span", {}, "noch ca. ", h("b", {}, fmtDur(j.eta))));
  else if (running) stats.push(h("span", { class: "muted" }, "Restzeit wird berechnet …"));
  stats.push(h("span", { class: "muted" }, (running ? "vergangen " : "Dauer ") + fmtDur(elapsed)));
  if (j.state === "error" && j.error) stats.push(h("span", { style: "color:var(--bad)" }, j.error));
  const log = h("div", { class: "log" }, S.logLines.map((l) =>
    h("div", { class: l.level }, h("span", { class: "t" }, new Date(l.t * 1000).toLocaleTimeString("de-DE")), l.msg)));
  bar.replaceChildren(
    h("div", { class: "top" },
      running ? h("div", { class: "spin" }) : null,
      h("b", {}, j.title), h("span", { class: "pill " + pill }, label),
      h("span", { class: "muted step" }, j.step || ""),
      h("span", { class: "spacer" }),
      h("button", { class: "btn sm", onclick: () => { S.jobOpen = !S.jobOpen; renderJob(); } }, S.jobOpen ? "Log ausblenden" : "Log"),
      running ? h("button", { class: "btn sm danger", onclick: guard(() => api("POST", "job/cancel")) }, "Abbrechen")
              : h("button", { class: "btn sm", onclick: () => { S.dismissed = j.id; renderJob(); } }, "Schließen")),
    h("div", { class: "progress" },
      h("div", { class: "bar big" + (running ? " run" : "") }, h("i", { style: `width:${pct}%` })),
      h("span", { class: "pct" }, Math.round(pct) + " %")),
    h("div", { class: "stats" }, stats),
    ...(S.jobOpen ? [log] : []));
  if (S.jobOpen) log.scrollTop = log.scrollHeight;
}

/* ---------------------------------------------------------------- modal */
function modal(build) {
  const root = $("#modal-root");
  const close = () => root.replaceChildren();
  const box = h("div", { class: "modal" });
  build(box, close);
  root.replaceChildren(h("div", { class: "back", onclick: (e) => { if (e.target.classList.contains("back")) close(); } }, box));
  return close;
}
function pickFolder(start, onPick) {
  modal((box, close) => {
    const list = h("div", { class: "pathlist" });
    const cur = h("code", {});
    const load = guard(async (p) => {
      const d = await get("fs?path=" + encodeURIComponent(p));
      cur.textContent = d.path;
      list.replaceChildren(
        ...(d.path !== "/" ? [h("div", { onclick: () => load(d.parent) }, "↩ ..")] : []),
        ...d.dirs.map((n) => h("div", { onclick: () => load((d.path === "/" ? "" : d.path) + "/" + n) }, "📁 " + n)));
      cur.dataset.path = d.path;
    });
    load(start || "/");
    box.append(h("h2", {}, "Ordner wählen"), cur, list,
      h("div", { class: "row" },
        h("button", { class: "btn", onclick: guard(async () => {
          const n = prompt("Name des neuen Ordners"); if (!n) return;
          await api("POST", "mkdir", { path: cur.dataset.path.replace(/\/$/, "") + "/" + n }); load(cur.dataset.path + "/" + n);
        }) }, "Neuer Ordner"),
        h("span", { class: "spacer" }),
        h("button", { class: "btn", onclick: close }, "Abbrechen"),
        h("button", { class: "btn primary", onclick: () => { onPick(cur.dataset.path); close(); } }, "Diesen Ordner nutzen")));
  });
}

/* ---------------------------------------------------------------- pages */
const stat = (title, value, sub, extra, ic) =>
  h("div", { class: "card stat" }, ic ? h("div", { class: "ico" }, icon(ic)) : null, h("h3", {}, title), h("div", { class: "v" }, value), h("div", { class: "s" }, sub), extra);

async function startBackup(ids, selection, targets, remember) {
  const body = ids ? { items: ids, selection: selection || {}, remember: !!remember } : {};
  if (targets && targets.length) body.targets = targets;
  await api("POST", "backup/start", body);
  S.dismissed = null; S.jobOpen = true; S.logNext = 0; S.logLines = [];
  await pollJob();
}

const PAGES = {
  async dashboard() {
    const [st, inv, pv, cfgNow, gaps] = await Promise.all([get("status"), get("inventory"), get("plans").catch(() => null), get("config"), get("gaps").catch(() => [])]);
    S.status = st; renderNav();
    const d = st.destination, used = d.total ? (1 - d.free / d.total) * 100 : 0;
    const lb = st.last_backup;
    const warns = [];
    if (!(st.targets || []).length) { /* kein Ziel: der Begrüßungstext oben genügt */ }
    else if (d.error) warns.push(["bad", d.share ? `Das Backup-Ziel ${d.share} ist nicht erreichbar: ${d.error}` : `Das Backup-Ziel ist nicht erreichbar: ${d.error}`]);
    else if (!d.share && !d.exists) warns.push(["bad", `Das Backup-Ziel ${d.path} existiert nicht. Bitte unter „Einstellungen“ eine Freigabe oder einen Ordner wählen.`]);
    else if (!d.writable) warns.push(["warn", `Das Backup-Ziel ${d.path} ist nicht beschreibbar (nur Wiederherstellung möglich).`]);
    if (st.boot && !st.boot.config && st.mode !== "rescue") warns.push(["warn", "Der Ordner /boot/config wurde nicht gefunden. Ist /boot in den Container eingebunden? Ohne ihn wird die Unraid-Konfiguration (Lizenz, Plugins, Einstellungen) nicht gesichert."]);
    if (!st.tools.restic) warns.push(["bad", "restic ist nicht installiert – neue Backups und deren Wiederherstellung sind nicht möglich. (Im Rescue-ISO erst ab dem nächsten Release enthalten.)"]);
    if (st.mode !== "rescue" && !st.tools.docker) warns.push(["info", "Docker-Socket nicht eingebunden – Container können nicht automatisch gestoppt werden."]);
    const zone = /([+-])(\d\d):(\d\d)$/.exec(st.now || "");
    if (zone && st.mode !== "rescue" && (zone[1] === "-" ? -1 : 1) * (+zone[2] * 60 + +zone[3]) !== -new Date(st.now).getTimezoneOffset())
      warns.push(["warn", `Der Server rechnet in einer anderen Zeitzone als dein Browser: Dort ist es gerade ${st.now.slice(11, 16)} Uhr. Zeitpläne laufen nach der Uhr des Servers. Die Zeitzone legst du mit der Variable TZ am Container fest, z. B. Europe/Berlin.`]);
    const rt = st.restore_test;
    if (rt && !rt.ok) warns.push(["bad", `Der letzte Restore-Test (${fmtAgo(rt.at)}) ist fehlgeschlagen: ${rt.error || "unbekannter Fehler"}`]);
    else if (rt) warns.push(["info", `Restore-Test ${fmtAgo(rt.at)} bestanden${rt.checksum_only ? " (verschlüsselte Archive nur per Prüfsumme)" : ` – ${rt.archives || 0} Archive gelesen, ${rt.files_sampled || 0} Stichproben entpackt`}.`]);
    const ageH = lb ? (Date.now() - new Date(lb.created)) / 36e5 : null;
    const noTarget = !(st.targets || []).length;
    if (noTarget && st.mode === "rescue") {
      const tile = (n, t, p, btn) => h("div", { class: "card" }, h("div", { class: "num" }, n), h("h2", {}, t), h("p", { class: "muted" }, p), btn);
      return h("div", {}, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Willkommen im Rescue-System"), h("p", {}, "Dein Server ist weg? Hier bekommst du alles zurück – in drei Schritten."))),
        h("div", { class: "big-tiles" },
          tile(1, "Backups finden", "Verbinde das Ziel, auf dem deine Backups liegen (NAS, SFTP, S3 oder USB-Platte) und gib Backup-Passwort oder Notfallschlüssel ein.", h("a", { class: "btn primary", href: "#settings" }, "Ziel verbinden")),
          tile(2, "Neuen Stick vorbereiten", "Binde den frischen Unraid-Stick ein. Die alte Konfiguration kommt dorthin.", h("a", { class: "btn", href: "#disks" }, "Laufwerke anzeigen")),
          tile(3, "Zurückspielen", "Wähle das Backup und stelle die Stick-Konfiguration her. Danach Unraid starten.", h("a", { class: "btn", href: "#restore" }, "Wiederherstellen"))));
    }
    const rescue = st.mode === "rescue";
    const level = noTarget ? "info" : !d.exists || d.error ? "bad" : !lb ? "warn" : ageH > 72 && !rescue ? "warn" : "ok";
    const heroTxt = {
      info: ["Willkommen – richte zuerst ein Backup-Ziel ein", st.mode === "rescue" ? "Trage dort die Freigabe oder den Server ein, auf dem deine Backups liegen. Danach kannst du wiederherstellen." : "Wähle, wohin gesichert werden soll (NAS-Freigabe, SFTP, S3 oder Laufwerk)."],
      bad: ["Backup-Ziel nicht erreichbar", "Prüfe die Einstellungen, bevor du sicherst."],
      warn: [lb ? "Das letzte Backup ist älter als 3 Tage" : "Noch kein Backup vorhanden", lb ? `Zuletzt gesichert ${fmtAgo(lb.created)}.` : "Sichere jetzt dein erstes komplettes Backup."],
      ok: ["Alles gesichert", `Letztes Backup ${fmtAgo(lb && lb.created)} · ${st.backups} Backup${st.backups === 1 ? "" : "s"} auf ${d.share || d.path}`],
    }[level];
    if (rescue && level === "ok") heroTxt.splice(0, 2, "Backups gefunden", `${st.backups} Backup${st.backups === 1 ? "" : "s"} auf ${d.share || d.path} · neuestes ${fmtAgo(lb.created)}`);
    if (rescue && level === "warn") heroTxt.splice(0, 2, "Keine Backups gefunden", "Prüfe unter Einstellungen den Ordner des Ziels und das Backup-Passwort bzw. den Notfallschlüssel.");
    if (rescue && level === "bad") heroTxt[1] = "Prüfe die Einstellungen, bevor du wiederherstellst.";
    // Lücken: was nicht (mehr) automatisch gesichert wird. Ohne ein einziges Backup steht oben ohnehin, was zu tun ist.
    const gapsNow = rescue || noTarget || !lb ? [] : gaps, late = gapsNow.filter((g) => g.reason === "stale");
    const heroWarn = level === "ok" && gapsNow.length > 0;
    if (heroWarn) heroTxt[0] = late.length ? "Nicht alles ist aktuell gesichert" : "Es wird nicht alles automatisch gesichert";
    const hero = h("div", { class: "card hero" },
      h("div", { class: "badge " + (heroWarn ? "warn" : level === "ok" ? "" : level) }, icon(level === "ok" && !heroWarn ? "shield" : "alert")),
      h("div", { class: "txt" }, h("h1", {}, heroTxt[0]), h("p", { class: "muted" }, heroTxt[1] + `  ·  Server „${st.hostname}“`)),
      h("div", { class: "act" }, noTarget
        ? h("a", { class: "btn primary", href: "#settings" }, "Ziel einrichten")
        : rescue ? h("a", { class: "btn primary", href: level === "ok" ? "#restore" : "#settings" }, icon(level === "ok" ? "restore" : "gear"), level === "ok" ? "Wiederherstellen" : "Einstellungen")
        : h("button", { class: "btn primary", disabled: !d.writable || !!d.error, onclick: guard(() => startBackup()) }, icon("save"), "Jetzt sichern")));
    return h("div", {},
      hero,
      warns.map(([c, m]) => h("div", { class: "notice " + c }, m)),
      gapsView(gapsNow, inv, pv),
      h("div", { class: "grid g4" },
        stat("Letztes Backup", lb ? fmtAgo(lb.created) : "Noch keins", lb ? `${fmtDate(lb.created)} · ${fmtBytes(lb.size)}` : rescue ? "im Ziel nichts gefunden" : "Erstelle jetzt dein erstes Backup", null, "clock"),
        stat("Gespeicherte Backups", String(st.backups), d.share ? `auf ${d.share}` : "im Ziel " + d.path, null, "stack"),
        stat("Speicherplatz im Ziel", fmtBytes(d.free) + " frei", `von ${fmtBytes(d.total)}`, h("div", { class: "bar" }, h("i", { style: `width:${used}%` })), "hdd"),
        rescue ? null : stat("Zeitplan", st.schedule_enabled && st.next_run ? fmtDate(st.next_run) : "Aus", st.schedule_enabled ? "nächster Lauf" : "Automatische Backups sind deaktiviert", null, "gear")),
      pv && !rescue ? sourcesView(pv, cfgNow, st, inv) : null);
  },

  async backup() {
    const [items, st, src, cfgNow] = await Promise.all([get("items?children=1"), get("status"),
      get("sources").catch(() => ({ containers: [], vms: [] })), get("config")]);
    const excl = cfgNow.exclude_dirs || {};
    // Container bzw. VMs -> ihre Ordner in appdata bzw. domains
    const groupsFor = (it) => {
      const cat = it.id === "appdata" ? src.containers : it.id === "domains" ? src.vms : null;
      if (!cat || !cat.length) return null;
      const names = new Set((it.children || []).map((c) => c.name)), used = new Set();
      const groups = cat.filter((x) => x.dirs.some((d) => names.has(d))).map((x) => {
        x.dirs.forEach((d) => used.add(d));
        return { title: x.name, icon: x.icon || "", kind: it.id === "domains" ? "vm" : "container", sub: x.image || "", state: x.state, dirs: x.dirs.filter((d) => names.has(d)), other: x.other || [] };
      });
      const orphan = [...names].filter((n) => !used.has(n));
      if (orphan.length) groups.push({ title: it.id === "appdata" ? "Weitere Ordner (gehören zu keinem Container)" : "Weitere Ordner (gehören zu keiner VM)", dirs: orphan, orphan: true, other: [] });
      const noData = cat.filter((x) => !x.dirs.some((d) => names.has(d)));
      return { groups, noData };
    };
    const model = new Map();     // id -> {on, kids:Set, it}
    for (const it of items) {
      const ex = new Set(excl[it.id] || []);
      const m = { it, on: !!(it.enabled && it.exists), kids: new Set((it.children || []).map((c) => c.name).filter((n) => !ex.has(n))), open: false };
      m.grp = groupsFor(it);
      m.open = !!m.grp;
      model.set(it.id, m);
    }
    let filter = "";
    const sizeCells = new Map(); // key -> [elements]
    const reg = (key, el) => { (sizeCells.get(key) || sizeCells.set(key, []).get(key)).push(el); return el; };
    const sizeText = (v) => v == null ? "…" : fmtBytes(v);
    const childSize = (it, n) => (it.children.find((c) => c.name === n) || {}).size;
    const itemSel = (m) => {                 // Größe der aktuellen Auswahl in diesem Element (null = noch unbekannt)
      if (!m.on) return 0;
      const ch = m.it.children || [];
      if (!ch.length || m.kids.size === ch.length) return m.it.size;
      let t = 0;
      for (const n of m.kids) { const v = childSize(m.it, n); if (v == null) return null; t += v; }
      return t;
    };
    const summary = h("div", { class: "sumbar" });
    const startBtn = h("button", { class: "btn primary", onclick: guard(async () => {
      const ids = [], selection = {};
      for (const [id, m] of model) {
        if (!m.on) continue;
        const ch = m.it.children || [];
        if (ch.length && m.kids.size === 0) continue;
        ids.push(id);
        if (ch.length && m.kids.size < ch.length) selection[id] = [...m.kids];
      }
      if (!ids.length) return toast("Nichts ausgewählt", true);
      const tg = (st.targets || []).filter((t) => pickedTargets.has(t.id));
      if ((st.targets || []).length && !tg.length) return toast("Kein Ziel ausgewählt", true);
      await startBackup(ids, selection, tg.map((t) => t.id), remember.checked);
    }) }, icon("save"), "Backup starten");
    const remember = h("input", { type: "checkbox" });      // aus: ein einmaliges Backup ändert die automatischen nicht
    const pickedTargets = new Set((st.targets || []).map((t) => t.id));
    const targetPick = (st.targets || []).length > 1 ? h("div", { class: "card", style: "margin-bottom:16px" },
      h("h2", {}, "Wohin sichern?"),
      h("div", { class: "chips" }, st.targets.map((t) => h("label", { class: "chip", style: "cursor:pointer;gap:8px" },
        h("input", { type: "checkbox", checked: true, onchange: (e) => { e.target.checked ? pickedTargets.add(t.id) : pickedTargets.delete(t.id); } }),
        t.name, h("span", { class: "muted" }, t.path))))) : null;
    const drawSummary = () => {
      let total = 0, unknown = false, nSrc = 0, nDirs = 0;
      for (const m of model.values()) {
        const v = itemSel(m);
        if (!m.on || (m.it.children?.length && !m.kids.size)) continue;
        nSrc++; if (m.it.children?.length) nDirs += m.kids.size;
        if (v == null) unknown = true; else total += v;
      }
      const est = st.last_speed && total ? fmtDur(total / st.last_speed) : null;
      summary.replaceChildren(
        h("div", {}, h("b", {}, `${nSrc} Quelle${nSrc === 1 ? "" : "n"}`), nDirs ? ` · ${nDirs} Ordner` : "", " ausgewählt"),
        h("div", { class: "big" }, (unknown ? "≥ " : "") + fmtBytes(total)),
        h("div", { class: "muted" }, est ? `geschätzte Dauer ca. ${est}${unknown ? "+" : ""}` : "Dauer wird beim Sichern berechnet"));
      startBtn.disabled = !nSrc;
    };
    const cardFor = (m) => {
      const it = m.it, ch = it.children || [];
      const cb = h("input", { type: "checkbox", checked: m.on, disabled: !it.exists });
      const sync = () => {
        cb.checked = m.on && (!ch.length || m.kids.size > 0);
        cb.indeterminate = m.on && ch.length > 0 && m.kids.size > 0 && m.kids.size < ch.length;
      };
      const list = h("div", { class: "kids" + (m.open ? "" : " hidden") });
      const drawKids = () => {
        if (m.grp) {
          const fl = filter;
          const sizeOf = (g) => { let t = 0; for (const d of g.dirs) t += childSize(it, d) || 0; return t; };
          const shown = m.grp.groups.filter((g) => !fl || g.title.toLowerCase().includes(fl) || g.dirs.some((d) => d.toLowerCase().includes(fl)))
            .sort((a, b) => (a.orphan ? 1 : 0) - (b.orphan ? 1 : 0) || (m.bySize ? sizeOf(b) - sizeOf(a) : 0));
          const bar = h("div", { class: "kidsbar" },
            h("span", { class: "muted" }, `${m.grp.groups.filter((g) => g.dirs.every((d) => m.kids.has(d))).length} von ${m.grp.groups.length} ausgewählt`),
            h("span", { class: "spacer" }),
            h("button", { class: "btn sm", onclick: () => { shown.forEach((g) => g.dirs.forEach((d) => m.kids.add(d))); m.on = true; sync(); drawKids(); drawSummary(); } }, "Alle"),
            h("button", { class: "btn sm", onclick: () => { shown.forEach((g) => g.dirs.forEach((d) => m.kids.delete(d))); sync(); drawKids(); drawSummary(); } }, "Keine"),
            h("button", { class: "btn sm", onclick: () => { m.bySize = !m.bySize; drawKids(); } }, m.bySize ? "Sortiert: Größe" : "Sortiert: Name"));
          const STATE = { running: "läuft", exited: "aus", "shut off": "aus", created: "nie gestartet", paused: "pausiert" };
          const rows = shown.map((g) => {
            const all = g.dirs.every((d) => m.kids.has(d)), some = g.dirs.some((d) => m.kids.has(d));
            const k = h("input", { type: "checkbox", checked: all });
            k.indeterminate = some && !all;
            k.addEventListener("change", () => {
              g.dirs.forEach((d) => (k.checked ? m.kids.add(d) : m.kids.delete(d)));
              if (m.kids.size && !m.on) m.on = true;
              sync(); drawKids(); drawSummary();
            });
            let total = 0, unknown = false;
            for (const d of g.dirs) { const v = childSize(it, d); if (v == null) unknown = true; else total += v; }
            const sub = [g.sub, g.dirs.length ? "Ordner: " + g.dirs.join(", ") : "", g.other.length ? "weitere Daten (nicht enthalten): " + g.other.join(", ") : ""].filter(Boolean).join(" · ");
            return h("label", { class: "kid", title: g.title + (sub ? "\n" + sub : "") }, k,
              g.orphan ? h("span", { class: "ava" }, "…") : h("span", { class: "ava" + (g.kind === "vm" ? " vm" : "") }, g.icon ? h("img", { src: g.icon, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (e) => { e.target.remove(); } }) : null, g.title.slice(0, 1).toUpperCase()),
              h("span", { class: "nm" }, h("b", {}, g.title), g.state ? h("span", { class: "pill " + (g.state === "running" ? "ok" : ""), style: "margin-left:8px" }, STATE[g.state] || g.state) : null,
                h("span", { class: "muted sub" }, sub)),
              h("span", { class: "sz" }, (unknown ? "≥ " : "") + fmtBytes(total)));
          });
          const extra = m.grp.noData.length ? [h("div", { class: "muted nodata" },
            `Ohne eigene Daten in ${it.id}: ${m.grp.noData.map((x) => x.name).join(", ")} – werden über ihre Docker-Vorlage wiederhergestellt.`)] : [];
          rows.unshift(bar);
          list.replaceChildren(...rows, ...extra);
          return;
        }
        list.replaceChildren(...ch.filter((c) => !filter || c.name.toLowerCase().includes(filter)).map((c) => {
          const k = h("input", { type: "checkbox", checked: m.kids.has(c.name), onchange: (e) => {
            e.target.checked ? m.kids.add(c.name) : m.kids.delete(c.name);
            if (m.kids.size && !m.on) m.on = true;
            sync(); drawSummary();
          } });
          return h("label", { class: "kid" }, k, h("span", { class: "nm" }, c.name), reg(it.id + "/" + c.name, h("span", { class: "sz" }, sizeText(c.size))));
        }));
      };
      cb.addEventListener("change", () => {
        m.on = cb.checked;
        m.kids = m.on ? new Set(ch.map((c) => c.name)) : new Set();
        drawKids(); sync(); drawSummary();
      });
      m.list = list;
      m.redraw = () => { drawKids(); };
      sync(); drawKids();
      const unit = m.grp ? (it.id === "appdata" ? "Container" : "VMs") : "Ordner";
      const cnt = m.grp ? m.grp.groups.length : ch.length;
      const toggle = ch.length ? h("button", { class: "btn sm", onclick: (e) => {
        m.open = !m.open; list.classList.toggle("hidden", !m.open);
        e.target.textContent = m.open ? `${unit} ausblenden` : `${cnt} ${unit} anzeigen`;
      } }, m.open ? `${unit} ausblenden` : `${cnt} ${unit} anzeigen`) : null;
      return h("div", { class: "card src" + (it.exists ? "" : " off") },
        h("div", { class: "srchead" }, cb,
          h("div", { class: "grow" }, h("b", {}, it.label), h("div", { class: "muted" }, it.hint),
            h("div", {}, h("code", {}, it.path), it.exists ? null : h("span", { class: "pill warn", style: "margin-left:8px" }, "nicht gefunden"),
              it.id === "flash" && st.boot && st.boot.kind !== "unknown" ? h("span", { class: "pill", style: "margin-left:8px" }, st.boot.kind === "usb" ? "USB-Stick" : "Interne Boot-Platte (" + (st.boot.fstype || "").toUpperCase() + ")") : null)),
          h("div", { class: "right" }, reg(it.id, h("div", { class: "big" }, it.exists ? sizeText(it.size) : "–")), toggle)),
        list);
    };
    const cards = h("div", { class: "grid" }, [...model.values()].map(cardFor));
    drawSummary();

    // Größen laufen im Hintergrund ein -> regelmäßig nachladen
    let polls = 0;
    const timer = setInterval(async () => {
      if (!document.body.contains(cards) || ++polls > 150) return clearInterval(timer);
      try {
        const fresh = await get("items?children=1");
        let pending = false;
        for (const f of fresh) {
          const m = model.get(f.id); if (!m) continue;
          if (f.size != null) { m.it.size = f.size; (sizeCells.get(f.id) || []).forEach((e) => (e.textContent = fmtBytes(f.size))); }
          else if (f.exists) pending = true;
          for (const c of f.children || []) {
            const cur = (m.it.children || []).find((x) => x.name === c.name);
            if (cur && c.size != null && cur.size == null) { cur.size = c.size; (sizeCells.get(f.id + "/" + c.name) || []).forEach((e) => (e.textContent = fmtBytes(c.size))); }
            if (c.size == null) pending = true;
          }
        }
        drawSummary();
        for (const m of model.values()) if (m.grp && m.redraw) m.redraw();
        if (!pending) clearInterval(timer);
      } catch (e) { /* kurz weg */ }
    }, 2000);

    const search = h("input", { type: "text", placeholder: "Container / Ordner filtern …", style: "max-width:240px", oninput: (e) => {
      filter = e.target.value.trim().toLowerCase();
      for (const m of model.values()) {
        if (filter && m.it.children?.length) m.open = true;
        if (m.list) m.list.classList.toggle("hidden", !m.open);
        m.redraw && m.redraw();
      }
    } });
    return h("div", {},
      h("div", { class: "head" }, h("div", {}, h("h1", {}, "Sichern"), h("p", {}, "Wähle aus, was ins Backup soll – Container und VMs lassen sich einzeln abwählen.")), search),
      targetPick,
      cards,
      h("label", { class: "switch", style: "margin:14px 2px" }, remember, h("div", {}, "Auswahl auch für automatische Backups übernehmen", h("small", {}, "Aus: gilt nur für dieses Backup. An: Abgewählte Container, VMs und Ordner werden auch in Zukunft nicht mehr automatisch gesichert – neue sind automatisch dabei."))),
      h("div", { class: "card sumcard" }, summary, startBtn),
      h("p", { class: "muted", style: "margin-top:14px" },
        "Tipp: Mit „Container vor Backup stoppen“ (Einstellungen) werden Container konsistent gesichert und danach wieder gestartet."));
  },

  /* ---- Wiederherstellen: Assistent in vier Schritten (was, welche Version, welche Dateien, wohin) ---- */
  async restore() {
    if (RW.legacy) return PAGES.restoreLegacy();
    if (!RW.item && RW.step) RW.step = 0;
    const [all, items, cfg, src] = await Promise.all([get("backups"), get("items"), get("config"),
      get("sources").catch(() => ({ containers: [], vms: [] }))]);
    const rs = all.filter((b) => b.engine === "restic");
    const legacy = all.filter((b) => b.engine !== "restic");
    const lab = new Map(items.map((i) => [i.id, i]));
    const nameOf = (id) => id === "__db" ? "Datenbank-Dumps" : (lab.get(id) || {}).label || id;
    const isDb = RW.item === "__db";
    const STEPS = isDb ? ["Was", "Version", "Dump"] : ["Was", "Version", "Dateien", "Wohin"];
    const go = (n) => { RW.step = n; render(); };
    const head = h("div", { class: "head" }, h("div", {}, h("h1", {}, "Wiederherstellen"), h("p", {}, "In vier Schritten: was, welche Version, welche Dateien, wohin.")));
    const stepper = h("div", { class: "rsteps" }, STEPS.map((t, i) => h("button", {
      class: "rstep" + (i === RW.step ? " on" : i < RW.step ? " done" : ""), disabled: i > RW.step,
      onclick: () => go(i) }, h("i", {}, i < RW.step ? "✓" : String(i + 1)), h("span", {}, t))));
    const crumb = () => h("div", { class: "rsum" },
      RW.item ? h("span", { class: "chip" }, nameOf(RW.item)) : null,
      RW.run ? h("span", { class: "chip" }, fmtDate((rs.find((b) => b.name === RW.run) || {}).created)) : null);
    if (!rs.length) {
      return h("div", {}, head, legacy.length
        ? h("div", { class: "card" }, h("p", {}, `Es gibt nur ${legacy.length} Backup(s) im alten Format.`), h("button", { class: "btn primary", onclick: () => { RW.legacy = true; render(); } }, "Alte Backups öffnen"))
        : h("div", { class: "card" }, h("div", { class: "empty" }, "In den Zielen wurden keine Backups gefunden.", h("br"),
            "Lege unter „Einstellungen“ ein Backup-Ziel an – auch ein Ziel, auf dem schon Backups liegen.")));
    }
    const body = h("div", {});
    const named = (id) => id === "appdata" || id === "domains";
    const slots = [];                                   // [Element, Backup-Name, Quelle, max] – Namen werden nachgeladen
    const namesSlot = (run, id, max) => { const el = h("div", { class: "nameslot muted" }, "…"); slots.push([el, run, id, max]); return el; };
    const fillNames = async () => {
      for (const [el, run, id, max] of slots) {          // nacheinander, damit das Ziel nicht überrannt wird
        if (!el.isConnected) return;
        try {
          const list = namesIn(await manifestOf(run), id, src);
          el.replaceChildren(list.length ? nameChips(list, max) : "keine Ordner");
        } catch (e) { el.replaceChildren("Inhalt nicht lesbar"); }
      }
    };
    const put = (...k) => body.append(...k.flat(2).filter((x) => x != null && x !== false));

    /* Schritt 1: Was */
    if (RW.step === 0) {
      const ids = new Map();
      for (const b of rs) for (const i of b.items) { const e = ids.get(i.id) || { n: 0, last: "", run: "" }; e.n++; if (b.created > e.last) { e.last = b.created; e.run = b.name; } ids.set(i.id, e); }
      const order = ["flash", "appdata", "domains", "libvirt"];
      const keys = [...ids.keys()].sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99 || a.localeCompare(b));
      const tile = (id, title, sub, meta, ic) => h("button", { class: "rcard" + (RW.item === id ? " on" : ""), onclick: () => {
        if (RW.item !== id) Object.assign(RW, { item: id, run: null, picks: new Set(), dir: "", mode: id === "flash" ? "config" : "all", dest: "orig", target: "", m: null });
        go(1); } }, h("span", { class: "ri" }, icon(ic)), h("b", {}, title), h("span", { class: "muted" }, sub), h("span", { class: "muted", style: "font-size:12.5px" }, meta), named(id) ? namesSlot(ids.get(id).run, id, 5) : null);
      put(h("h2", {}, "Was möchtest du zurückholen?"),
        h("div", { class: "rgrid" },
          keys.map((id) => tile(id, nameOf(id), (lab.get(id) || {}).hint || "", `${ids.get(id).n} Version${ids.get(id).n === 1 ? "" : "en"} · zuletzt ${fmtAgo(ids.get(id).last)}`, id === "flash" ? "shield" : id === "domains" || id === "libvirt" ? "stack" : "save")),
          cfg.db_dumps && cfg.db_dumps.enabled ? tile("__db", "Datenbank-Dumps", "PostgreSQL, MariaDB, SQLite – einzeln einspielen", "aus jedem Backup mit Dumps", "disk") : null),
        legacy.length ? h("p", { class: "muted", style: "margin-top:18px" }, `${legacy.length} Backup(s) im alten Format: `, h("a", { href: "#", onclick: (e) => { e.preventDefault(); RW.legacy = true; render(); } }, "öffnen")) : null);
    }

    /* Schritt 2: Version */
    if (RW.step === 1) {
      const targets = [...new Set(rs.map((b) => b.target_name))];
      const mine = rs.filter((b) => (isDb || b.items.some((i) => i.id === RW.item)) && (!RW.tsel || b.target_name === RW.tsel));
      const shown = RW.showAll ? mine : mine.slice(0, 20);
      put(h("div", { class: "row", style: "margin-bottom:10px" }, h("h2", { style: "margin:0" }, "Welche Version?"), h("span", { class: "spacer" }),
        targets.length > 1 ? h("select", { class: "sm", onchange: (e) => { RW.tsel = e.target.value; render(); } },
          h("option", { value: "" }, "Alle Ziele"), targets.map((t) => h("option", { value: t, selected: RW.tsel === t }, t))) : null),
        mine.length ? h("div", { class: "card list" }, shown.map((b, ix) => h("div", { class: "ver", onclick: () => { RW.run = b.name; RW.m = null; RW.picks = new Set(); RW.dir = ""; go(2); } },
          h("div", {}, h("b", {}, fmtDate(b.created)), ix === 0 && !RW.tsel ? h("span", { class: "pill ok", style: "margin-left:8px" }, "neueste") : null,
            h("div", { class: "muted" }, `${fmtAgo(b.created)} · ${b.host} · Unraid ${b.unraid_version || "?"}`),
            named(RW.item) ? namesSlot(b.name, RW.item, 8) : isDb ? null : h("div", { class: "muted" }, nameOf(RW.item))),
          h("div", { class: "chips" }, h("span", { class: "chip" }, b.target_name), b.plan && b.plan !== "manual" ? h("span", { class: "chip" }, "Plan: " + b.plan) : b.plan === "manual" ? h("span", { class: "chip" }, "manuell") : null),
          h("div", { class: "muted", style: "text-align:right" }, b.size ? fmtBytes(b.size) : ""))))
          : h("div", { class: "card muted" }, "Keine Version gefunden."),
        mine.length > shown.length ? h("button", { class: "btn", style: "margin-top:10px", onclick: () => { RW.showAll = true; render(); } }, `Alle ${mine.length} anzeigen`) : null,
        h("div", { class: "row", style: "margin-top:16px" }, h("button", { class: "btn", onclick: () => go(0) }, "Zurück")));
    }

    /* Schritt 3: Dateien (bzw. Datenbank-Dump) */
    if (RW.step === 2) {
      if (!RW.m || RW.mName !== RW.run) { RW.m = await manifestOf(RW.run); RW.mName = RW.run; }
      const m = RW.m;
      if (isDb) {
        const dbs = m.databases || [];
        put(h("h2", {}, "Welcher Dump soll eingespielt werden?"), dbs.length ? h("div", { class: "card list" }, dbs.map((d) => {
          const nm = d.container || (d.source || "").split("/").pop();
          return h("div", { class: "ver", style: "cursor:default" }, h("div", {}, h("b", {}, nm), h("span", { class: "pill", style: "margin-left:8px" }, d.kind),
            h("div", { class: "muted" }, d.ok ? fmtBytes(d.bytes_stored) + " gespeichert" : "Dump fehlgeschlagen: " + (d.error || "unbekannt"))),
            h("span", {}), h("div", { style: "text-align:right" }, d.ok ? h("button", { class: "btn sm primary", onclick: () => confirmRestoreDb(RW.run, d) }, "Einspielen…") : null));
        })) : h("div", { class: "card muted" }, "Dieses Backup enthält keine Datenbank-Dumps."),
          h("p", { class: "muted", style: "font-size:12.5px" }, "SQL-Dumps werden in den laufenden Container eingespielt (am besten in eine frische, leere Datenbank). SQLite-Dateien ersetzen das Original, das als .pre-restore-… erhalten bleibt."),
          h("div", { class: "row" }, h("button", { class: "btn", onclick: () => go(1) }, "Zurück")));
      } else {
        const it = m.items.find((i) => i.id === RW.item);
        if (!it) { put(h("div", { class: "notice bad" }, "Dieses Element ist in der gewählten Version nicht enthalten."), h("button", { class: "btn", onclick: () => go(1) }, "Andere Version wählen")); }
        else {
          const modes = RW.item === "flash"
            ? [["config", "Nur Konfiguration (config, extra)", "Empfohlen für einen frischen Stick: Lizenz, Array, Shares, Plugins."],
               ["syslinux", "Konfiguration + Boot-Optionen", "Zusätzlich syslinux."], ["all", "Alles im Backup", ""]]
            : [["all", "Alles wiederherstellen", `${fmtBytes(it.bytes_raw || 0)} insgesamt`]];
          modes.push(["some", "Bestimmte Dateien und Ordner auswählen", "Blättere durch das Backup und hake an, was zurück soll."]);
          const radios = modes.map(([v, t, sub]) => h("label", { class: "switch", style: "margin-bottom:8px" },
            h("input", { type: "radio", name: "rmode", checked: RW.mode === v, onchange: () => { RW.mode = v; render(); } }), h("div", {}, t, sub ? h("small", {}, sub) : null)));
          const area = h("div", {});
          if (RW.mode === "some") {
            let r;
            try { r = await get(`backup/ls?name=${encodeURIComponent(RW.run)}&item=${encodeURIComponent(RW.item)}&path=${encodeURIComponent(RW.dir)}`); }
            catch (e) { r = { entries: [], error: e.message }; }
            const parts = RW.dir ? RW.dir.split("/") : [];
            const covered = (p) => { for (const x of RW.picks) if (p === x || p.startsWith(x + "/")) return true; return false; };
            const crumbs = h("div", { class: "crumbs" }, h("a", { onclick: () => { RW.dir = ""; render(); } }, it.source),
              ...parts.flatMap((p, ix) => [h("span", {}, "/"), h("a", { onclick: () => { RW.dir = parts.slice(0, ix + 1).join("/"); render(); } }, p)]));
            area.append(...[crumbs, r.error ? h("div", { class: "notice bad" }, r.error) : null,
              h("div", { class: "card tree" }, r.entries.length ? r.entries.map((e) => {
                const rel = (RW.dir ? RW.dir + "/" : "") + e.name, isDir = e.type === "dir", inh = [...RW.picks].some((x) => rel.startsWith(x + "/"));
                return h("div", { class: "trow" },
                  h("input", { type: "checkbox", checked: covered(rel), disabled: inh, title: inh ? "Über den Ordner darüber ausgewählt" : "", onchange: (ev) => { ev.target.checked ? RW.picks.add(rel) : RW.picks.delete(rel); render(); } }),
                  h("span", { class: "tn" + (isDir ? " dir" : ""), onclick: isDir ? () => { RW.dir = rel; render(); } : null }, (isDir ? "📁 " : "📄 ") + e.name),
                  h("span", { class: "muted" }, isDir ? "" : fmtBytes(e.size)));
              }) : h("div", { class: "muted", style: "padding:12px" }, "Leer.")),
              RW.picks.size ? h("div", { class: "chips", style: "margin-top:10px" }, [...RW.picks].map((p) => h("span", { class: "chip" }, p, h("a", { style: "margin-left:8px;cursor:pointer", title: "Entfernen", onclick: () => { RW.picks.delete(p); render(); } }, "×")))) : h("p", { class: "muted" }, "Noch nichts ausgewählt.")].filter((x) => x != null));
          }
          const ok = RW.mode !== "some" || RW.picks.size > 0;
          const inside = named(RW.item) ? namesIn(m, RW.item, src) : [];
          put(h("h2", {}, `Was von „${nameOf(RW.item)}“?`),
            inside.length ? h("div", { style: "margin-bottom:14px" }, h("div", { class: "muted", style: "margin-bottom:6px" }, "In dieser Version gesichert:"), nameChips(inside)) : null,
            radios, area,
            h("div", { class: "row", style: "margin-top:16px" }, h("button", { class: "btn", onclick: () => go(1) }, "Zurück"), h("span", { class: "spacer" }),
              h("button", { class: "btn primary", disabled: !ok, onclick: () => { if (!RW.target) RW.target = ""; go(3); } }, "Weiter")));
        }
      }
    }

    /* Schritt 4: Wohin */
    if (RW.step === 3 && !isDb) {
      if (!RW.m || RW.mName !== RW.run) { RW.m = await manifestOf(RW.run); RW.mName = RW.run; }
      const it = RW.m.items.find((i) => i.id === RW.item);
      const FLASH = { config: ["./config", "./extra"], syslinux: ["./config", "./extra", "./syslinux"], all: [] };
      const only = RW.item === "flash" && RW.mode !== "some" ? FLASH[RW.mode] : RW.mode === "some" ? [...RW.picks].map((p) => "./" + p) : [];
      const curTarget = () => RW.dest === "orig" ? it.source : RW.target.trim();
      const tcode = h("code", {}, curTarget() || "–");
      const CONF = [["rename", "Vorhandenes umbenennen (empfohlen)", "Was schon da ist, bekommt den Zusatz .pre-restore-…; nichts geht verloren."],
        ["overwrite", "Vorhandenes überschreiben", "Dateien mit gleichem Namen werden ersetzt."],
        ["changed", "Nur Geänderte ersetzen", "Unveränderte Dateien bleiben unberührt (schnell)."],
        ["skip", "Vorhandenes nicht anfassen", "Nur fehlende Dateien werden zurückgeholt."]];
      const run = (b) => (rs.find((x) => x.name === RW.run) || {})[b];
      const what = RW.mode === "some" ? `${RW.picks.size} ausgewählte Datei(en)/Ordner` : RW.item === "flash" ? ({ config: "Konfiguration", syslinux: "Konfiguration + Boot-Optionen", all: "alles" })[RW.mode] : "alles";
      const warn = RW.item === "appdata" && RW.dest === "orig" ? "Stoppe die betroffenen Docker-Container vor dem Einspielen, sonst überschreiben sie die Daten wieder."
        : RW.item === "domains" && RW.dest === "orig" ? "Fahre die betroffenen VMs vor dem Einspielen herunter." : null;
      put(h("h2", {}, "Wohin soll es?"),
        h("label", { class: "switch", style: "margin-bottom:8px" }, h("input", { type: "radio", name: "rdest", checked: RW.dest === "orig", onchange: () => { RW.dest = "orig"; render(); } }),
          h("div", {}, "An den ursprünglichen Ort", h("small", {}, h("code", {}, it.source)))),
        h("label", { class: "switch", style: "margin-bottom:8px" }, h("input", { type: "radio", name: "rdest", checked: RW.dest === "alt", onchange: () => { RW.dest = "alt"; render(); } }),
          h("div", {}, "In einen anderen Ordner (als Kopie)", h("small", {}, "Zum Nachschauen oder wenn das Original unangetastet bleiben soll."))),
        RW.dest === "alt" ? h("div", { class: "row", style: "flex-wrap:nowrap;margin:0 0 14px 34px" },
          h("input", { type: "text", class: "mono", placeholder: "/mnt/user/wiederhergestellt", value: RW.target, oninput: (e) => { RW.target = e.target.value; chk(); } }),
          h("button", { class: "btn", onclick: (e) => pickFolder(RW.target || "/mnt/user", (v) => { RW.target = v; e.target.previousSibling.value = v; chk(); }) }, "…")) : null,
        h("h3", { style: "margin-top:18px" }, "Wenn es die Datei oder den Ordner dort schon gibt"),
        CONF.map(([v, t, sub]) => h("label", { class: "switch", style: "margin-bottom:8px" }, h("input", { type: "radio", name: "rconf", checked: RW.conflict === v, onchange: () => { RW.conflict = v; render(); } }), h("div", {}, t, h("small", {}, sub)))),
        warn ? h("div", { class: "notice warn" }, warn) : null,
        h("div", { class: "card", style: "margin-top:16px;background:var(--panel2);box-shadow:none" }, h("h3", { style: "margin-top:0" }, "Zusammenfassung"),
          h("div", { class: "sumgrid" }, h("span", { class: "muted" }, "Was"), h("span", {}, nameOf(RW.item) + " – " + what),
            named(RW.item) ? [h("span", { class: "muted" }, "Enthält"), h("span", {}, namesIn(RW.m, RW.item, src).map((x) => x.name).join(", "))] : null,
            h("span", { class: "muted" }, "Version"), h("span", {}, fmtDate(run("created")) + " · " + (run("target_name") || "")),
            h("span", { class: "muted" }, "Ziel"), tcode,
            h("span", { class: "muted" }, "Konflikte"), h("span", {}, CONF.find((c) => c[0] === RW.conflict)[1]))));
      const go2 = h("button", { class: "btn primary", onclick: () => {
        const target = curTarget();
        if (!target.startsWith("/")) return toast("Bitte einen absoluten Zielpfad angeben (beginnt mit /)", true);
        confirmRestore(RW.run, [{ id: RW.item, target, only, conflict: RW.conflict }], false);
      } }, icon("restore"), "Wiederherstellen…");
      const chk = () => { go2.disabled = !(RW.dest === "orig" || RW.target.trim().startsWith("/")); tcode.textContent = curTarget() || "–"; };
      chk();
      put(h("div", { class: "row", style: "margin-top:16px" }, h("button", { class: "btn", onclick: () => go(2) }, "Zurück"), h("span", { class: "spacer" }), go2));
    }
    setTimeout(fillNames);                               // erst wenn die Seite eingehängt ist
    return h("div", {}, head, stepper, h("div", { class: "card rbody" }, body));
  },

  async restoreLegacy() {
    const backups = await get("backups");
    const detail = h("div", {});
    const list = h("div", { class: "card" });
    const draw = () => {
      list.replaceChildren(h("h2", {}, "Vorhandene Backups"),
        backups.length ? h("table", {}, h("tbody", {}, backups.map((b) =>
          h("tr", { class: "click" + (S.sel === b.name ? " sel" : ""), onclick: () => { S.sel = b.name; draw(); showDetail(b.name); } },
            h("td", {}, h("b", {}, fmtDate(b.created)), b.encrypted ? h("span", { class: "pill ok", style: "margin-left:8px" }, "🔒 verschlüsselt") : null,
              b.engine === "restic" ? h("span", { class: "pill", style: "margin-left:8px" }, b.target_name) : h("span", { class: "pill warn", style: "margin-left:8px" }, "Altformat"),
              h("div", { class: "muted" }, `${b.host} · Unraid ${b.unraid_version || "?"}`)),
            h("td", { style: "text-align:right" }, b.size ? fmtBytes(b.size) : "", h("div", { class: "muted" }, b.items.map((i) => i.id).join(", "))))))) :
          h("div", { class: "empty" }, "In den Zielen wurden keine Backups gefunden.", h("br"), "Lege unter „Einstellungen“ ein Backup-Ziel an – auch ein Ziel, auf dem schon Backups liegen."));
    };
    const showDetail = guard(async (name) => {
      const m = await get("backup?name=" + encodeURIComponent(name));
      const pick = new Map(m.items.map((i) => [i.id, { on: true, target: i.source, only: i.id === "flash" ? "config" : "all",
        mode: "all", dirs: new Set(i.dirs || []) }]));
      const flashOpts = { config: ["./config", "./extra"], syslinux: ["./config", "./extra", "./syslinux"], all: [] };
      const inv = m.inventory || {};
      const group = (t, arr) => arr && arr.length ? h("div", { style: "margin-bottom:10px" }, h("b", {}, `${t} (${arr.length})`),
        h("div", { class: "chips" }, arr.map((x) => h("span", { class: "chip" }, x.name || x)))) : null;
      detail.replaceChildren(h("div", { class: "card", style: "margin-top:16px" },
        h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Backup vom " + fmtDate(m.created)), h("span", { class: "spacer" }),
          h("a", { class: "btn sm", href: "/api/backup/profile?name=" + encodeURIComponent(name), target: "_blank", rel: "noopener" }, "Steckbrief"),
          h("button", { class: "btn sm", onclick: guard(async () => { await api("POST", "verify/start", { backup: name }); S.dismissed = null; S.jobOpen = true; S.logNext = 0; S.logLines = []; pollJob(); }) }, "Integrität prüfen"),
          h("button", { class: "btn sm danger", onclick: () => modal((box, close) => box.append(
            h("h2", {}, "Backup löschen?"), h("p", {}, `${fmtDate(m.created)} wird unwiderruflich entfernt.`),
            h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
              h("button", { class: "btn danger solid", onclick: guard(async () => { await api("DELETE", "backup?name=" + encodeURIComponent(name)); close(); S.sel = null; render(); }) }, "Löschen")))) }, "Löschen")),
        h("h3", { style: "margin-top:18px" }, "Was wiederhergestellt werden soll"),
        h("table", {}, h("tbody", {}, m.items.map((i) => {
          const p = pick.get(i.id);
          return h("tr", {},
            h("td", { style: "width:36px" }, h("input", { type: "checkbox", checked: true, onchange: (e) => { p.on = e.target.checked; } })),
            h("td", {}, h("b", {}, i.label), h("div", { class: "muted" }, fmtBytes(i.bytes_stored) + " gespeichert"),
              i.include ? h("div", { class: "muted" }, "Nur enthalten: " + i.include.join(", ")) : null,
              i.id !== "flash" && i.dirs && i.dirs.length ? (() => {
                const box = h("div", { class: "kids hidden", style: "margin-top:8px;border:1px solid var(--line);border-radius:10px" },
                  i.dirs.map((d) => h("label", { class: "kid" },
                    h("input", { type: "checkbox", checked: true, onchange: (e) => { e.target.checked ? p.dirs.add(d) : p.dirs.delete(d); } }),
                    h("span", { class: "nm" }, d))));
                return h("div", { style: "margin-top:8px" },
                  h("select", { onchange: (e) => { p.mode = e.target.value; box.classList.toggle("hidden", p.mode !== "some"); } },
                    h("option", { value: "all" }, "Alles wiederherstellen"),
                    h("option", { value: "some" }, `Nur bestimmte Ordner (${i.dirs.length} zur Auswahl)`)),
                  box,
                  h("div", { class: "muted", style: "margin-top:4px;font-size:12.5px" }, "Vorhandene Ordner gleichen Namens werden vorher umbenannt (.pre-restore-…)."));
              })() : null,
              i.id === "flash" ? h("div", { style: "margin-top:8px" }, h("select", { onchange: (e) => { p.only = e.target.value; } },
                h("option", { value: "config" }, "Nur Konfiguration (config, extra) – empfohlen für frischen Stick"),
                h("option", { value: "syslinux" }, "Konfiguration + Boot-Optionen (syslinux)"),
                h("option", { value: "all" }, "Alles im Archiv"))) : null),
            h("td", { style: "min-width:260px" }, h("label", { class: "f" }, "Ziel"),
              h("div", { class: "row", style: "flex-wrap:nowrap" }, h("input", { type: "text", value: i.source, oninput: (e) => { p.target = e.target.value; } }),
                h("button", { class: "btn sm", onclick: (e) => pickFolder(p.target, (v) => { p.target = v; e.target.closest("td").querySelector("input").value = v; }) }, "…"))));
        }))),
        (m.databases && m.databases.length) ? h("div", {},
          h("h3", { style: "margin-top:18px" }, "Datenbank-Dumps"),
          h("table", {}, h("tbody", {}, m.databases.map((d) => {
            const nm = d.container || (d.source || "").split("/").pop();
            return h("tr", {},
              h("td", {}, h("b", {}, nm), h("span", { class: "pill", style: "margin-left:8px" }, d.kind),
                d.encrypted ? h("span", { class: "pill ok", style: "margin-left:6px" }, "🔒") : null,
                h("div", { class: "muted" }, d.ok ? fmtBytes(d.bytes_stored) + " gespeichert" : "Dump fehlgeschlagen: " + (d.error || "unbekannt")),
                d.kind === "sqlite" ? h("div", { class: "muted" }, d.source) : null),
              h("td", { style: "text-align:right" }, d.ok ? h("button", { class: "btn sm", onclick: () => confirmRestoreDb(name, d) }, "Einspielen…") : null));
          }))),
          h("div", { class: "muted", style: "margin-top:4px;font-size:12.5px" },
            "SQL-Dumps werden in den laufenden Container eingespielt (am besten in eine frische, leere Datenbank). SQLite-Dateien ersetzen das Original, das als .pre-restore-… erhalten bleibt.")) : null,
        h("h3", { style: "margin-top:18px" }, "Inhalt zum Zeitpunkt des Backups"),
        group("Container", inv.containers), group("Plugins", inv.plugins), group("VMs", inv.vms), group("Docker-Templates", inv.templates),
        h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }),
          h("button", { class: "btn primary", onclick: () => {
            const sel = m.items.filter((i) => pick.get(i.id).on).map((i) => {
              const p = pick.get(i.id);
              const only = i.id === "flash" ? flashOpts[p.only]
                : p.mode === "some" ? [...p.dirs].map((d) => "./" + d) : [];
              return { id: i.id, target: p.target, only, partial: p.mode === "some" && i.id !== "flash" };
            });
            if (!sel.length) return toast("Nichts ausgewählt", true);
            if (sel.some((x) => x.partial && !x.only.length)) return toast("Keine Ordner ausgewählt", true);
            confirmRestore(name, sel, m.items.some((i) => i.encrypted && sel.some((x) => x.id === i.id)));
          } }, icon("restore"), "Wiederherstellen…"))));
    });
    draw();
    if (S.sel && backups.some((b) => b.name === S.sel)) showDetail(S.sel);
    return h("div", {}, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Wiederherstellen"), h("p", {}, "Backups im alten Format (tar/age).")), h("button", { class: "btn", onclick: () => { RW.legacy = false; render(); } }, "← Zum Assistenten")), list, detail);
  },

  async settings() {
    const cfg = await get("config");
    try { S.status = await get("status"); } catch (e) { /* Anzeige des letzten Tests ist optional */ }
    const c = JSON.parse(JSON.stringify(cfg));
    const dayNames = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
    const dest = h("input", { type: "text", value: c.destination, oninput: (e) => { c.destination = e.target.value; } });
    const sw = (label, sub, key, obj = c) => h("label", { class: "switch field" },
      h("input", { type: "checkbox", checked: obj[key], onchange: (e) => { obj[key] = e.target.checked; } }), h("div", {}, label, h("small", {}, sub)));
    const destBox = h("div", {});
    const drawDest = () => {
      if (!c.share.enabled) {
        destBox.replaceChildren(h("div", { class: "field" }, h("label", { class: "f" }, "Backup-Ziel (Ordner)"),
          h("div", { class: "row", style: "flex-wrap:nowrap" }, dest, h("button", { class: "btn", onclick: () => pickFolder(c.destination, (v) => { c.destination = v; dest.value = v; }) }, "Wählen"))));
        return;
      }
      const sh = c.share;
      const shareIn = h("input", { type: "text", value: sh.share, placeholder: sh.type === "nfs" ? "/mnt/user/backups" : "backups", oninput: (e) => { sh.share = e.target.value; } });
      const result = h("div", { style: "margin-top:10px" });
      const field = (label, input) => h("div", { class: "field" }, h("label", { class: "f" }, label), input);
      const body = () => ({ type: sh.type, host: sh.host, share: sh.share, subpath: sh.subpath, user: sh.user, password: sh.password || "", smb_version: sh.smb_version });
      destBox.replaceChildren(
        h("div", { class: "grid", style: "grid-template-columns:1fr 2fr" },
          field("Typ", h("select", { onchange: (e) => { sh.type = e.target.value; drawDest(); } },
            h("option", { value: "smb", selected: sh.type === "smb" }, "SMB / CIFS (Windows, NAS, Unraid)"),
            h("option", { value: "nfs", selected: sh.type === "nfs" }, "NFS"))),
          field("Server (IP oder Name)", h("input", { type: "text", value: sh.host, placeholder: "192.168.1.20", oninput: (e) => { sh.host = e.target.value; } }))),
        field(sh.type === "nfs" ? "Export-Pfad" : "Freigabe", h("div", { class: "row", style: "flex-wrap:nowrap" }, shareIn,
          sh.type === "smb" ? h("button", { class: "btn", onclick: guard(async () => {
            const r = await api("POST", "share/list", { host: sh.host, user: sh.user, password: sh.password || "" });
            if (!r.shares.length) return toast("Keine Freigaben gefunden", true);
            modal((box, close) => box.append(h("h2", {}, "Freigaben auf " + sh.host),
              h("div", { class: "pathlist" }, r.shares.map((n) => h("div", { onclick: () => { sh.share = n; shareIn.value = n; close(); } }, "📁 " + n))),
              h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Schließen"))));
          }) }, "Suchen") : null)),
        field("Unterordner in der Freigabe", h("input", { type: "text", value: sh.subpath, placeholder: "unraid-backups", oninput: (e) => { sh.subpath = e.target.value; } })),
        sh.type === "smb" ? h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Benutzer (leer = Gast)", h("input", { type: "text", value: sh.user, autocomplete: "off", oninput: (e) => { sh.user = e.target.value; } })),
          field("Passwort", h("input", { type: "password", autocomplete: "new-password", placeholder: sh.has_password ? "•••••••• (gespeichert)" : "", oninput: (e) => { sh.password = e.target.value; } }))) : null,
        h("button", { class: "btn", onclick: guard(async () => {
          result.replaceChildren(h("span", { class: "muted" }, "Verbinde …"));
          try {
            const r = await api("POST", "share/test", body());
            result.replaceChildren(h("div", { class: "notice " + (r.writable ? "info" : "warn") },
              r.writable ? "✔ Verbunden, beschreibbar. " : "Verbunden, aber nur lesbar. ",
              fmtBytes(r.free) + " frei. ", r.backups ? `${r.backups} Backup(s) gefunden.` : "Noch keine Backups dort."));
          } catch (e) { result.replaceChildren(h("div", { class: "notice bad" }, e.message)); }
        }) }, "Verbindung testen"), result);
    };
    drawDest();
    const NFIELDS = {
      ntfy: [["url", "Server (leer = ntfy.sh)"], ["topic", "Topic"], ["token", "Zugriffstoken (optional)", "password"]],
      gotify: [["url", "Server-URL (z. B. http://192.168.1.5:8070)"], ["token", "App-Token", "password"]],
      telegram: [["token", "Bot-Token", "password"], ["chat_id", "Chat-ID"]],
      discord: [["url", "Webhook-URL"]],
      webhook: [["url", "URL (erhält JSON POST)"]],
      smtp: [["host", "Server"], ["port", "Port"], ["security", "Verschlüsselung", "security"], ["user", "Benutzer"],
        ["password", "Passwort", "password"], ["sender", "Absender"], ["to", "Empfänger"]],
    };
    const NTYPES = { ntfy: "ntfy", gotify: "Gotify", telegram: "Telegram", discord: "Discord", webhook: "Webhook (JSON)", smtp: "E-Mail (SMTP)" };
    const nBox = h("div", {});
    (c.notify.targets || []).forEach((t) => { t.collapsed = true; });
    const drawNotify = () => {
      const n = c.notify;
      nBox.replaceChildren(
        sw("Bei Erfolg benachrichtigen", "Nach jedem erfolgreichen Backup oder Restore, mit Liste der gesicherten Container, VMs und Ordner.", "on_success", n),
        sw("Bei Fehlern benachrichtigen", "Empfohlen. Sofort, wenn etwas schiefgeht.", "on_error", n),
        sw("Bei Lücken benachrichtigen", "Höchstens einmal am Tag: wenn etwas nicht automatisch gesichert wird oder ein geplanter Lauf ausgeblieben ist.", "on_gaps", n),
        ...n.targets.map((t, ix) => h("div", { class: "card", style: "background:var(--panel2);margin-bottom:12px;box-shadow:none" },
          h("div", { class: "row", style: t.collapsed ? "" : "margin-bottom:12px" },
            h("button", { class: "btn sm", title: t.collapsed ? "Aufklappen" : "Einklappen", onclick: () => { t.collapsed = !t.collapsed; drawNotify(); } }, t.collapsed ? "▸" : "▾"),
            h("span", { class: "pill" }, NTYPES[t.type]),
            t.collapsed ? h("b", {}, t.name || NTYPES[t.type]) : null,
            t.collapsed ? h("span", { class: "muted" }, t.url || t.topic || t.host || t.to || "") : null,
            t.collapsed ? null : h("input", { type: "text", value: t.name || "", placeholder: "Name (optional)", style: "max-width:220px", oninput: (e) => { t.name = e.target.value; } }),
            h("span", { class: "spacer" }),
            h("button", { class: "btn sm danger", onclick: () => { n.targets.splice(ix, 1); drawNotify(); } }, "Entfernen")),
          t.collapsed ? null : h("div", { class: "grid", style: "grid-template-columns:repeat(auto-fit,minmax(200px,1fr))" },
            NFIELDS[t.type].map(([k, label, kind]) => h("div", {}, h("label", { class: "f" }, label),
              kind === "security"
                ? h("select", { onchange: (e) => { t[k] = e.target.value; } },
                    [["starttls", "STARTTLS (587)"], ["ssl", "SSL/TLS (465)"], ["none", "Keine (25)"]].map(([v, l]) => h("option", { value: v, selected: (t[k] || "starttls") === v }, l)))
                : h("input", { type: kind === "password" ? "password" : "text", value: kind === "password" ? "" : (t[k] || ""),
                    autocomplete: "new-password", placeholder: kind === "password" && t["has_" + k] ? "•••••••• (gespeichert)" : "",
                    oninput: (e) => { t[k] = e.target.value; } })))))),
        h("div", { class: "row" },
          h("select", { id: "ntype", style: "max-width:220px" }, Object.entries(NTYPES).map(([v, l]) => h("option", { value: v }, l))),
          h("button", { class: "btn", onclick: () => {
            const type = $("#ntype").value;
            n.targets.push({ id: "t" + Date.now().toString(36), type, name: "" });
            drawNotify();
          } }, "+ Ziel hinzufügen"),
          h("span", { class: "spacer" }),
          h("button", { class: "btn primary", onclick: () => saveAll() }, "Speichern"),
          n.targets.length ? h("button", { class: "btn", onclick: guard(async () => {
            const r = await api("POST", "notify/test", { targets: n.targets });
            r.results.forEach((x) => toast((x.name || "Ziel") + ": " + (x.error ? "Fehler – " + x.error : "gesendet ✔"), !!x.error));
          }) }, "Testnachricht senden") : null));
    };
    drawNotify();
    const MTYPES = { healthchecks: "Healthchecks.io (oder kompatibel)", kuma: "Uptime Kuma (Push-Monitor)", url: "Einfache URL (GET nach Erfolg)" };
    const MHINT = {
      healthchecks: "Ping-URL der Prüfung, z. B. https://hc-ping.com/<uuid>. Sendet Start, Erfolg und Fehler; bleibt der Ping zur erwarteten Zeit aus, schlägt Healthchecks Alarm.",
      kuma: "Push-URL des Monitors (Typ „Push“), z. B. http://kuma:3001/api/push/<token>. Setze das Heartbeat-Intervall auf etwas über dem Backup-Abstand.",
      url: "Wird nach jedem erfolgreichen Backup einmal aufgerufen. Fehler werden nicht gemeldet – dafür sorgt das Ausbleiben des Aufrufs.",
    };
    const mBox = h("div", {});
    const drawMon = () => {
      const m = c.monitor;
      mBox.replaceChildren(
        sw("Ping-Überwachung aktiv", "Meldet jedes Backup an einen Überwachungsdienst – und schlägt Alarm, wenn ein geplantes Backup ausbleibt (Rechner aus, Container tot, Zeitplan kaputt).", "enabled", m),
        h("div", { class: "field" }, h("label", { class: "f" }, "Dienst"),
          h("select", { onchange: (e) => { m.type = e.target.value; drawMon(); } },
            Object.entries(MTYPES).map(([v, l]) => h("option", { value: v, selected: m.type === v }, l)))),
        h("div", { class: "field" }, h("label", { class: "f" }, "Ping-URL"),
          h("input", { type: "text", class: "mono", autocomplete: "off", value: m.url || "",
            placeholder: m.has_url ? "gespeichert (" + m.host + ") – leer lassen zum Beibehalten" : "https://…",
            oninput: (e) => { m.url = e.target.value; } }),
          h("div", { class: "muted", style: "margin-top:6px;font-size:12.5px" }, MHINT[m.type])),
        h("div", { class: "row" },
          h("button", { class: "btn", onclick: guard(async () => {
            await api("POST", "monitor/test", { type: m.type, url: m.url || undefined });
            toast("Testping gesendet ✔");
          }) }, "Testping senden"),
          m.has_url ? h("button", { class: "btn sm danger", onclick: () => { m.clear_url = true; m.has_url = false; m.url = ""; m.enabled = false; drawMon(); toast("URL wird beim Speichern entfernt"); } }, "URL entfernen") : null,
          h("span", { class: "muted" }, "Healthchecks: schreibt nur ins Log. Kuma: setzt den Monitor auf „up“.")));
    };
    drawMon();
    // ---- Backup-Ziele ----
    const tBox = h("div", {});
    const tpl = TARGET_TPL;
    const saveTargets = guard(async () => {
      S.config = await api("PUT", "config", { targets: c.targets });
      c.targets = JSON.parse(JSON.stringify(S.config.targets));
      S.status = await get("status"); drawTargets();
    });
    const editTarget = (orig) => modal((box, close) => {
      const { t, body, result, test } = targetForm(orig);
      box.append(h("h2", {}, orig.id ? "Ziel bearbeiten" : "Ziel hinzufügen"), body, result,
        h("div", { class: "row", style: "margin-top:12px" }, h("button", { class: "btn", onclick: test }, "Verbindung testen"), h("span", { class: "spacer" }),
          h("button", { class: "btn", onclick: close }, "Abbrechen"),
          h("button", { class: "btn primary", onclick: () => {
            if (orig.id) c.targets = c.targets.map((x) => x.id === orig.id ? t : x); else c.targets.push(t);
            close(); saveTargets();
          } }, "Speichern")));
    });
    const drawTargets = () => {
      const stt = new Map(((S.status && S.status.targets) || []).map((x) => [x.id, x]));
      tBox.replaceChildren(
        ...(c.targets.length ? c.targets.map((t) => {
          const x = stt.get(t.id);
          return h("div", { class: "card", style: "background:var(--panel2);margin-bottom:12px;box-shadow:none" },
            h("div", { class: "row" }, h("b", {}, t.name), h("span", { class: "pill" }, { folder: "Ordner", smb: "SMB", nfs: "NFS", sftp: "SFTP", s3: "S3" }[t.kind]),
              x && x.error ? h("span", { class: "pill bad" }, "nicht erreichbar") : x && x.exists ? h("span", { class: "pill ok" }, x.free ? fmtBytes(x.free) + " frei" : "erreichbar") : null,
              !t.enabled ? h("span", { class: "pill warn" }, "pausiert") : null,
              h("span", { class: "spacer" }),
              h("button", { class: "btn sm", onclick: () => { t.enabled = !t.enabled; saveTargets(); } }, t.enabled ? "Pausieren" : "Aktivieren"),
              h("button", { class: "btn sm", onclick: () => editTarget(t) }, "Bearbeiten"),
              h("button", { class: "btn sm danger", onclick: () => modal((box, close) => box.append(h("h2", {}, "Ziel entfernen?"),
                h("p", {}, `„${t.name}“ wird aus der Liste entfernt. Die dort gespeicherten Backups bleiben unverändert liegen und lassen sich später wieder als Ziel hinzufügen.`),
                h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
                  h("button", { class: "btn danger solid", onclick: () => { c.targets = c.targets.filter((y) => y.id !== t.id); close(); saveTargets(); } }, "Entfernen")))) }, "Entfernen")),
            h("div", { class: "muted", style: "margin-top:6px" }, t.kind === "folder" ? t.path
              : t.kind === "s3" ? `s3://${t.endpoint}/${t.bucket}${t.prefix ? "/" + t.prefix : ""}`
              : t.kind === "sftp" ? `sftp://${t.user}@${t.host}${t.port && t.port !== 22 ? ":" + t.port : ""}/${(t.path || "").replace(/^\//, "")}`
              : `${t.kind === "nfs" ? "" : "//"}${t.host}${t.kind === "nfs" ? ":" : "/"}${t.share}${t.subpath ? "/" + t.subpath : ""}`),
            x && x.error ? h("div", { class: "notice bad", style: "margin-top:8px" }, x.error) : null);
        }) : [h("div", { class: "empty" }, "Noch kein Ziel. Lege ein Ziel an, bevor du das erste Backup startest.")]),
        h("div", { class: "row" }, h("button", { class: "btn primary", onclick: () => editTarget(tpl()) }, "+ Ziel hinzufügen"),
          h("span", { class: "muted" }, "Mehrere Ziele sind möglich – jedes Backup kann auf alle oder ausgewählte Ziele gehen.")));
    };
    drawTargets();
    // ---- Verschlüsselung & Notfallschlüssel ----
    const secBox = h("div", {});
    const showKey = (key, first) => modal((box, close) => {
      box.append(h("h2", {}, "Notfallschlüssel"),
        h("div", { class: "notice warn" }, first ? [h("b", {}, "Jetzt sichern! "), "Drucke ihn aus oder bewahre ihn getrennt vom Server auf (Passwortmanager, Safe). "] : null,
          "Mit diesem Schlüssel – oder dem Backup-Passwort – lässt sich jedes Backup öffnen. Ohne beides sind die Daten unwiderruflich unlesbar."),
        h("pre", { class: "mono", style: "font-size:20px;text-align:center;padding:16px;border:1px dashed var(--line);border-radius:10px;user-select:all" }, key),
        h("div", { class: "row" }, h("button", { class: "btn", onclick: () => { navigator.clipboard && navigator.clipboard.writeText(key); toast("Kopiert"); } }, "Kopieren"),
          h("button", { class: "btn", onclick: () => window.print() }, "Drucken"), h("span", { class: "spacer" }), h("button", { class: "btn primary", onclick: () => { close(); drawSec(); } }, "Erledigt")));
    });
    const drawSec = () => {
      const has = c.emergency_key;
      secBox.replaceChildren(
        h("p", { class: "muted", style: "margin-top:0" }, "Alle Backups sind mit restic verschlüsselt (AES-256) und lassen sich nur mit dem Backup-Passwort oder dem Notfallschlüssel öffnen. Das Backup-Passwort wird automatisch erzeugt und liegt im Konfigurationsordner dieses Programms (/config) – nicht im Backup-Ziel. Wer nur das Ziel stiehlt, kann nichts lesen."),
        has ? h("div", { class: "notice info" }, "✔ Ein Notfallschlüssel wurde erzeugt und allen Zielen hinzugefügt.") :
          h("div", { class: "notice warn" }, "Es gibt noch keinen Notfallschlüssel. Ohne ihn sind deine Backups verloren, wenn dieser Server samt Konfigurationsordner ausfällt."),
        h("div", { class: "row" },
          has ? h("button", { class: "btn", onclick: guard(printEmergencySheet) }, "Notfallblatt drucken") : null,
          has ? h("button", { class: "btn", onclick: guard(async () => { const r = await api("POST", "crypto/emergency", { action: "show", confirm: true }); showKey(r.key, false); }) }, "Notfallschlüssel anzeigen")
            : h("button", { class: "btn primary", onclick: guard(async () => {
                const r = await api("POST", "crypto/emergency", {});
                c.emergency_key = true; showKey(r.key, true);
                if (Object.keys(r.errors || {}).length) toast("Nicht in allen Zielen hinzugefügt: " + Object.keys(r.errors).join(", "), true);
              }) }, "Notfallschlüssel erzeugen")));
    };
    drawSec();
    // ---- Zeitpläne ----
    c.schedules = c.schedules || [];
    const schedBox = h("div", {});
    const daysPick = (obj) => h("div", { class: "days" }, dayNames.map((n, d) => h("label", {}, h("input", { type: "checkbox", checked: obj.days.includes(d),
      onchange: (e) => { const x = new Set(obj.days); e.target.checked ? x.add(d) : x.delete(d); obj.days = [...x].sort(); } }), h("span", {}, n))));
    const drawSched = () => {
      const one = (sc, std) => h("div", { class: "card", style: "background:var(--panel2);box-shadow:none;margin-bottom:12px;padding:16px" },
        h("div", { class: "row", style: "margin-bottom:10px" },
          std ? h("b", {}, "Standard") : h("input", { type: "text", value: sc.name, placeholder: "Name", style: "max-width:220px", oninput: (e) => { sc.name = e.target.value; } }),
          h("span", { class: "spacer" }),
          std ? h("label", { class: "switch" }, h("input", { type: "checkbox", checked: sc.enabled, onchange: (e) => { sc.enabled = e.target.checked; } }), h("div", {}, "aktiv"))
              : h("button", { class: "btn sm danger", onclick: () => { c.schedules = c.schedules.filter((x) => x !== sc); drawSched(); } }, "Entfernen")),
        h("div", { class: "row", style: "align-items:flex-start;gap:20px" },
          h("div", {}, h("label", { class: "f" }, "Uhrzeit"), h("input", { type: "time", value: sc.time, style: "width:130px", oninput: (e) => { sc.time = e.target.value; } })),
          h("div", {}, h("label", { class: "f" }, "Wochentage"), daysPick(sc))));
      schedBox.replaceChildren(
        h("p", { class: "muted", style: "margin-top:0" }, "Jede Quelle, jeder Container und jede VM kann in der Übersicht einem Zeitplan zugeordnet werden. Ohne eigene Wahl gilt „Standard“. Läuft eine Quelle in mehreren Plänen, bleiben je Plan die letzten Läufe erhalten."),
        one(c.schedule, true), ...c.schedules.map((x) => one(x, false)),
        h("button", { class: "btn", onclick: () => {
          const base = "plan"; let n = 1; while (c.schedules.some((x) => x.id === base + n)) n++;
          c.schedules.push({ id: base + n, name: "Zeitplan " + (c.schedules.length + 1), time: "04:00", days: [0, 1, 2, 3, 4, 5, 6] }); drawSched();
        } }, "+ Zeitplan"));
    };
    drawSched();
    // ---- Zugang zur Oberfläche ----
    const accBox = h("div", {});
    const drawAcc = () => {
      const src = S.status && S.status.auth_source, on = !!(S.status && S.status.auth);
      if (src === "env") {
        accBox.replaceChildren(h("div", { class: "notice info" }, "🔒 Die Anmeldung ist aktiv. Das Passwort kommt aus der Container-Variable ", h("code", {}, "UB_PASSWORD"),
          " – ändere es dort (Unraid: Docker → Container bearbeiten)."));
        return;
      }
      const cur = h("input", { type: "password", autocomplete: "current-password" }), nw = h("input", { type: "password", autocomplete: "new-password" }), nw2 = h("input", { type: "password", autocomplete: "new-password" });
      const send = (newPw) => guard(async () => {
        if (newPw && nw.value !== nw2.value) throw new Error("Die beiden neuen Passwörter sind nicht gleich.");
        await api("POST", "auth/password", { current: cur.value, new: newPw ? nw.value : "" });
        toast(newPw ? "Passwort gespeichert" : "Passwort entfernt");
        S.status = await get("status"); renderNav(); drawAcc();
      });
      accBox.replaceChildren(
        on ? h("div", { class: "notice info" }, "🔒 Die Oberfläche verlangt eine Anmeldung.") : h("div", { class: "notice warn" }, "Kein Passwort: Jeder im Netzwerk kann diese Oberfläche öffnen und damit deinen Server steuern. Setze ein Passwort – und stelle sie nicht ohne HTTPS ins Internet."),
        on ? h("div", { class: "field" }, h("label", { class: "f" }, "Aktuelles Passwort"), cur) : null,
        h("div", { class: "grid", style: "grid-template-columns:1fr 1fr;gap:14px" },
          h("div", { class: "field" }, h("label", { class: "f" }, on ? "Neues Passwort (mind. 8 Zeichen)" : "Passwort (mind. 8 Zeichen)"), nw),
          h("div", { class: "field" }, h("label", { class: "f" }, "Wiederholen"), nw2)),
        h("div", { class: "row" }, h("button", { class: "btn primary", onclick: send(true) }, on ? "Passwort ändern" : "Passwort festlegen"),
          on ? h("button", { class: "btn danger", onclick: send(false) }, "Passwort entfernen") : null),
        on ? h("p", { class: "muted", style: "font-size:12.5px;margin-top:10px" }, "Andere angemeldete Geräte müssen sich nach einer Änderung neu anmelden. Vergessen? Lösche /config/auth.json oder setze UB_PASSWORD.") : null);
    };
    drawAcc();
    const rtBox = h("div", {});
    const drawRt = () => {
      const r = c.restore_test, last = S.status && S.status.restore_test;
      rtBox.replaceChildren(
        h("p", { class: "muted", style: "margin-top:0" }, "Eine Prüfsumme sagt nur, dass die Datei unverändert ist – nicht, dass sich das Backup auch wiederherstellen lässt. Der Restore-Test liest das Backup wirklich (Archive komplett, Datenbank-Dumps, SQLite-Integritätsprüfung) und entpackt zufällige Dateien zur Probe. Bei Fehlern kommt eine Benachrichtigung."),
        sw("Regelmäßig testen", "Prüft automatisch das neueste Backup (oder ein zufälliges).", "enabled", r),
        h("div", { class: "grid", style: "grid-template-columns:repeat(auto-fit,minmax(180px,1fr))" },
          h("div", { class: "field" }, h("label", { class: "f" }, "Uhrzeit"), h("input", { type: "time", value: r.time, oninput: (e) => { r.time = e.target.value; } })),
          h("div", { class: "field" }, h("label", { class: "f" }, "Stichproben je Archiv"), h("input", { type: "number", min: 1, max: 100, value: r.sample, oninput: (e) => { r.sample = parseInt(e.target.value || "10", 10); } })),
          h("div", { class: "field" }, h("label", { class: "f" }, "Welches Backup?"), h("select", { onchange: (e) => { r.which = e.target.value; } },
            [["latest", "Das neueste"], ["random", "Ein zufälliges (testet auch ältere)"]].map(([v, t]) => h("option", { value: v, selected: r.which === v }, t)))),
          h("div", { class: "field" }, h("label", { class: "f" }, "Daten prüfen (% je Test)"), h("input", { type: "number", min: 0, max: 100, value: r.read_percent == null ? 5 : r.read_percent, oninput: (e) => { r.read_percent = parseInt(e.target.value || "0", 10); } }))),
        h("div", { class: "field" }, h("label", { class: "f" }, "Wochentage"),
          h("div", { class: "days" }, dayNames.map((n, d) => h("label", {}, h("input", { type: "checkbox", checked: r.days.includes(d),
            onchange: (e) => { const x = new Set(r.days); e.target.checked ? x.add(d) : x.delete(d); r.days = [...x].sort(); } }), h("span", {}, n))))),
        h("div", { class: "muted", style: "font-size:12.5px;margin-bottom:12px" }, "Je Test wird ein Teil der gespeicherten Daten komplett gelesen (bei Cloud-Zielen verursacht das Datenverkehr – klein halten). Zusätzlich werden zufällige Dateien je Quelle zurückgeholt und geprüft. Für alte Archive (Altformat) gilt: verschlüsselte nur per Prüfsumme, den privaten Schlüssel speichert der Server bewusst nicht."),
        h("div", { class: "row" },
          h("button", { class: "btn", onclick: () => modal((box, close) => {
            let key = "";
            box.append(h("h2", {}, "Restore-Test jetzt starten"),
              h("p", {}, "Testet das neueste Backup."),
              h("div", { class: "field" }, h("label", { class: "f" }, "Privater Schlüssel (optional, nur für verschlüsselte Backups – für den vollständigen Test)"),
                h("textarea", { rows: 3, class: "mono", placeholder: "AGE-SECRET-KEY-1…", oninput: (e) => { key = e.target.value; } })),
              h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
                h("button", { class: "btn primary", onclick: guard(async () => {
                  await api("POST", "restoretest/start", { key: key.trim() || undefined });
                  key = ""; close(); S.dismissed = null; S.jobOpen = true; S.logNext = 0; S.logLines = []; pollJob();
                }) }, "Test starten")));
          }) }, "Jetzt testen"),
          last ? h("span", { class: "pill " + (last.ok ? "ok" : "bad") }, (last.ok ? "✔ " : "✖ ") + "letzter Test " + fmtAgo(last.at)) : h("span", { class: "muted" }, "noch nie getestet"),
          last && !last.ok ? h("span", { class: "muted" }, last.error) : null));
    };
    drawRt();
    const encBox = h("div", {});
    const saveEnc = guard(async () => {
      S.config = await api("PUT", "config", { encryption: c.encryption });
      toast("Gespeichert"); S.status = await get("status"); drawEnc();
    });
    const setupKey = () => modal((box, close) => {
      let pair = null, saved = false, manual = "";
      const body = h("div", {});
      const go = h("button", { class: "btn primary", disabled: true, onclick: guard(async () => {
        c.encryption = { enabled: true, recipient: pair ? pair.public : manual.trim() };
        await saveEnc(); close();
      }) }, "Verschlüsselung aktivieren");
      const draw = () => {
        go.disabled = !(pair ? saved : /^age1[a-z0-9]{58}$/.test(manual.trim()));
        if (!pair) {
          body.replaceChildren(
            h("p", {}, "Es wird ein Schlüsselpaar erzeugt. Der ", h("b", {}, "öffentliche"), " Schlüssel bleibt auf dem Server und verschlüsselt neue Backups. Den ",
              h("b", {}, "privaten"), " Schlüssel bekommst du einmalig angezeigt – nur damit lässt sich ein Backup wieder öffnen."),
            h("div", { class: "row" }, h("button", { class: "btn primary", onclick: guard(async () => { pair = await api("POST", "crypto/generate"); draw(); }) }, "Schlüsselpaar erzeugen")),
            h("details", { style: "margin-top:16px" }, h("summary", { class: "muted", style: "cursor:pointer" }, "Oder eigenen öffentlichen Schlüssel eintragen"),
              h("div", { class: "field", style: "margin-top:10px" }, h("label", { class: "f" }, "Öffentlicher age-Schlüssel (age1…)"),
                h("input", { type: "text", class: "mono", oninput: (e) => { manual = e.target.value; draw(); } }))));
          return;
        }
        body.replaceChildren(
          h("div", { class: "notice warn" }, h("b", {}, "Jetzt sichern! "), "Ohne diesen privaten Schlüssel sind die Backups unwiderruflich unlesbar. Er wird nicht auf dem Server gespeichert und kann nicht erneut angezeigt werden."),
          h("textarea", { readonly: true, rows: 3, onclick: (e) => e.target.select() }, pair.private),
          h("div", { class: "row", style: "margin:10px 0 14px" },
            h("button", { class: "btn", onclick: () => {
              const a = h("a", { href: URL.createObjectURL(new Blob([pair.file], { type: "text/plain" })), download: "unraid-backup-schluessel.txt" });
              document.body.append(a); a.click(); a.remove();
            } }, "Als Datei speichern"),
            h("button", { class: "btn", onclick: async () => { try { await navigator.clipboard.writeText(pair.private); toast("Kopiert"); } catch (e) { toast("Kopieren nicht möglich – bitte manuell markieren", true); } } }, "Kopieren")),
          h("label", { class: "switch" }, h("input", { type: "checkbox", onchange: (e) => { saved = e.target.checked; draw(); } }),
            h("div", {}, "Ich habe den Schlüssel sicher gespeichert", h("small", {}, "z. B. im Passwortmanager, als Ausdruck oder auf einem separaten Stick – nicht nur auf diesem Server."))));
      };
      draw();
      box.append(h("h2", {}, "Verschlüsselung einrichten"), body,
        h("div", { class: "row", style: "margin-top:18px" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"), go));
    });
    const drawEnc = () => {
      const e = c.encryption;
      encBox.replaceChildren(
        S.status && !S.status.tools.age ? h("div", { class: "notice warn" }, "age ist nicht installiert – Verschlüsselung ist in dieser Umgebung nicht möglich.") : null,
        e.enabled
          ? h("div", {}, h("p", {}, h("span", { class: "pill ok" }, "🔒 aktiv"), "  Neue Backups werden mit age verschlüsselt (Archive enden auf ", h("code", {}, ".age"), ")."),
              h("label", { class: "f" }, "Öffentlicher Schlüssel"), h("code", { style: "display:block;word-break:break-all;margin-bottom:14px" }, e.recipient),
              h("div", { class: "row" },
                h("button", { class: "btn", onclick: setupKey }, "Neuen Schlüssel erzeugen"),
                h("button", { class: "btn danger", onclick: () => { c.encryption = { enabled: false, recipient: e.recipient }; saveEnc(); } }, "Deaktivieren")),
              h("p", { class: "muted", style: "margin-top:12px" }, "Bereits erstellte Backups bleiben verschlüsselt und brauchen weiterhin ihren privaten Schlüssel."))
          : h("div", {}, h("p", {}, "Schützt Appdata, Lizenzschlüssel und Konfiguration, falls das Backup-Medium oder die Freigabe in falsche Hände gerät."),
              h("button", { class: "btn primary", onclick: setupKey }, "Verschlüsselung einrichten")),
        h("p", { class: "muted", style: "margin-top:12px;font-size:13px" },
          "Hinweis: Dateinamen, Inventar (Containernamen, Plugins) und der Server-Steckbrief bleiben lesbar; der Inhalt der Archive ist verschlüsselt."));
    };
    drawEnc();
    const itemsBox = h("div", {});
    const drawItems = () => itemsBox.replaceChildren(h("table", {}, h("tbody", {}, c.items.map((it, ix) => h("tr", {},
      h("td", { style: "width:36px" }, h("input", { type: "checkbox", checked: it.enabled, title: "Standardmäßig sichern", onchange: (e) => { it.enabled = e.target.checked; } })),
      h("td", {}, it.builtin ? h("div", { style: "font-weight:650;padding:2px 0" }, it.label) : h("input", { type: "text", value: it.label, placeholder: "Name", oninput: (e) => { it.label = e.target.value; } }),
        h("div", { class: "row", style: "margin-top:8px;flex-wrap:nowrap" }, h("input", { type: "text", class: "mono", value: it.path, placeholder: "/mnt/user/…",
          oninput: (e) => { it.path = e.target.value; },
          onblur: (e) => { if (!e.target.value.trim().startsWith("/") || e.target.value.trim() === "/") { e.target.value = it.path = it.last_ok || it.path; } else { it.last_ok = e.target.value.trim(); } } }),
          h("button", { class: "btn sm", onclick: () => pickFolder(it.path, (v) => { it.path = v; drawItems(); }) }, "…")),
        h("label", { class: "f", style: "margin-top:8px" }, "Ausschlüsse (ein Muster pro Zeile, relativ z. B. ./Cache)"),
        h("textarea", { oninput: (e) => { it.exclude = e.target.value.split("\n").map((x) => x.trim()).filter(Boolean); } }, (it.exclude || []).join("\n"))),
      h("td", { style: "width:90px" }, h("label", { class: "row", title: "Sparse-Dateien effizient behandeln (VM-Disks)" }, h("input", { type: "checkbox", checked: it.sparse, disabled: !!it.builtin, onchange: (e) => { it.sparse = e.target.checked; } }), "sparse"),
        it.builtin ? null : h("button", { class: "btn sm danger", style: "margin-top:8px", onclick: () => { c.items.splice(ix, 1); drawItems(); } }, "Entfernen")))))),
      h("button", { class: "btn", style: "margin-top:10px", onclick: () => {
        c.items.push({ id: "custom" + (c.items.length + 1), label: "Eigener Ordner", path: "/mnt/user/", enabled: true, sparse: false, builtin: false, exclude: [] }); drawItems();
      } }, "+ Eigenen Ordner hinzufügen"));
    drawItems();
    const snap = () => JSON.stringify(c, (k, v) => (k === "collapsed" ? undefined : v));
    let saved = snap();
    S.dirty = () => snap() !== saved;
    const saveAll = guard(async () => {
      S.config = await api("PUT", "config", c);
      c.notify = JSON.parse(JSON.stringify(S.config.notify)); c.notify.targets.forEach((t) => { t.collapsed = true; });       // gespeicherter Stand (Geheimnisse nur als „gespeichert“)
      saved = snap(); drawNotify();
      toast("Gespeichert"); S.status = await get("status");
    });
    return h("div", {},
      h("div", { class: "head" }, h("div", {}, h("h1", {}, "Einstellungen")),
        h("button", { class: "btn primary", onclick: saveAll }, "Speichern")),
      h("div", { class: "card", style: "margin-bottom:16px" }, h("h2", {}, "Backup-Ziele"), tBox),
      h("div", { class: "grid g2" },
        h("div", { class: "card" }, h("h2", {}, "Ziel & Verhalten"),
          h("div", { class: "field" }, h("label", { class: "f" }, "Läufe behalten je Ziel (0 = alle)"),
            h("input", { type: "number", min: 0, max: 365, value: c.retention, oninput: (e) => { c.retention = parseInt(e.target.value || "0", 10); } })),
          sw("Container vor Backup stoppen", "Nur die Container, deren Daten gesichert werden. Sie werden danach wieder gestartet, auch nach Abbruch.", "stop_containers"),
          sw("VMs vor Backup herunterfahren", "Für konsistente VM-Disks. VMs werden danach wieder gestartet.", "stop_vms"),
          sw("Datenbanken als Dump sichern", "PostgreSQL- und MariaDB/MySQL-Container werden vor dem Backup per Dump gesichert (konsistent, auch bei laufendem Container).", "enabled", c.db_dumps),
          sw("SQLite-Dateien in Appdata mitsichern", "Sucht .db/.sqlite-Dateien und sichert sie per sqlite3-Backup. Kann bei großem Appdata (z. B. Plex) dauern.", "sqlite", c.db_dumps)),
        h("div", { class: "card" }, h("h2", {}, "Zeitpläne"), schedBox)),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Verschlüsselung & Notfallschlüssel"), secBox),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Zugang zur Oberfläche"), accBox),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Benachrichtigungen"), nBox),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Restore-Test"), rtBox),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Ping-Überwachung"), mBox),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Quellen"), itemsBox));
  },

  async disks() {
    const devs = await get("disks");
    const flat = [];
    const walk = (d, depth) => { flat.push([d, depth]); (d.children || []).forEach((c) => walk(c, depth + 1)); };
    devs.filter((d) => d.type !== "loop" && d.type !== "rom").forEach((d) => walk(d, 0));
    const net = { type: "smb", host: "", share: "", user: "", password: "", name: "netz" };
    const mountDev = (d) => modal((box, close) => {
      let name = (d.label || d.name || "disk").replace(/[^A-Za-z0-9_-]/g, "");
      let ro = false;
      box.append(h("h2", {}, "Einbinden: " + d.path),
        h("div", { class: "notice warn" }, "Achtung: Unraid-Array-Disks (Parity-geschützt) niemals direkt beschreiben – das macht die Parität ungültig. Schreiben nur auf den neuen Unraid-Stick, Cache-Pools oder Backup-Laufwerke."),
        h("div", { class: "field" }, h("label", { class: "f" }, "Name"), h("input", { type: "text", value: name, oninput: (e) => { name = e.target.value; } })),
        h("label", { class: "switch field" }, h("input", { type: "checkbox", onchange: (e) => { ro = e.target.checked; } }), h("div", {}, "Nur lesend einbinden")),
        h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
          h("button", { class: "btn primary", onclick: guard(async () => {
            const r = await api("POST", "mount", { type: "device", device: d.path, name, readonly: ro });
            toast("Eingebunden unter " + r.mountpoint); close(); render();
          }) }, "Einbinden")));
    });
    return h("div", {},
      h("div", { class: "head" }, h("div", {}, h("h1", {}, "Laufwerke"), h("p", {}, "Backup-Medium oder neuen Unraid-Stick einbinden.")),
        h("button", { class: "btn", onclick: render }, "Aktualisieren")),
      h("div", { class: "card" }, h("table", {},
        h("thead", {}, h("tr", {}, ["Gerät", "Größe", "Dateisystem", "Name", "Eingebunden", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, flat.map(([d, depth]) => h("tr", {},
          h("td", { style: `padding-left:${10 + depth * 20}px` }, h("code", {}, d.path), d.model ? h("div", { class: "muted" }, d.model) : null),
          h("td", {}, fmtBytes(d.size)), h("td", {}, d.fstype || "–"), h("td", {}, d.label || "–"),
          h("td", {}, d.mountpoint ? h("code", {}, d.mountpoint) : "–"),
          h("td", {}, d.fstype && !d.mountpoint ? h("button", { class: "btn sm", onclick: () => mountDev(d) }, "Einbinden")
            : d.mountpoint?.startsWith("/mnt/ub/") ? h("button", { class: "btn sm", onclick: guard(async () => { await api("POST", "umount", { mountpoint: d.mountpoint }); render(); }) }, "Lösen") : null)))))),
      h("div", { class: "card", style: "margin-top:16px" }, h("h2", {}, "Netzwerk-Freigabe einbinden"),
        h("div", { class: "grid g4" },
          h("div", {}, h("label", { class: "f" }, "Typ"), h("select", { onchange: (e) => { net.type = e.target.value; } }, h("option", { value: "smb" }, "SMB/CIFS"), h("option", { value: "nfs" }, "NFS"))),
          h("div", {}, h("label", { class: "f" }, "Server (IP/Name)"), h("input", { type: "text", oninput: (e) => { net.host = e.target.value; } })),
          h("div", {}, h("label", { class: "f" }, "Freigabe / Export"), h("input", { type: "text", placeholder: "backups bzw. /mnt/user/backups", oninput: (e) => { net.share = e.target.value; } })),
          h("div", {}, h("label", { class: "f" }, "Name lokal"), h("input", { type: "text", value: net.name, oninput: (e) => { net.name = e.target.value; } })),
          h("div", {}, h("label", { class: "f" }, "Benutzer (SMB)"), h("input", { type: "text", oninput: (e) => { net.user = e.target.value; } })),
          h("div", {}, h("label", { class: "f" }, "Passwort (SMB)"), h("input", { type: "password", oninput: (e) => { net.password = e.target.value; } }))),
        h("div", { class: "row", style: "margin-top:14px" }, h("button", { class: "btn primary", onclick: guard(async () => {
          const r = await api("POST", "mount", net); toast("Eingebunden unter " + r.mountpoint); render();
        }) }, "Einbinden"))));
  },

  async guide() {
    const code = (t) => h("code", {}, t);
    return h("div", {},
      h("div", { class: "head" }, h("div", {}, h("h1", {}, "Hilfe & Notfall"), h("p", {}, "So bekommst du deinen Server nach einem Totalausfall zurück.")),
        h("button", { class: "btn", onclick: guard(printEmergencySheet) }, "Notfallblatt drucken")),
      h("div", { class: "card" }, h("ol", { class: "steps" },
        h("li", {}, h("b", {}, "Backup-Ziel und Schlüssel bereithalten"), "Wo liegen die Backups (NAS-Freigabe, SFTP/S3-Zugangsdaten, USB-Platte)? Dazu das ", h("b", {}, "Backup-Passwort"), " oder den ausgedruckten ", h("b", {}, "Notfallschlüssel"), " – ohne beides sind die Backups nicht lesbar."),
        h("li", {}, h("b", {}, "Neuen Unraid-Stick erstellen"), "Mit dem offiziellen USB Creator von Unraid einen frischen Stick erzeugen (Lizenz-Hinweis unten). Lief dein Server mit interner Boot-Platte, ist das ein temporärer Stick (siehe Kasten unten)."),
        h("li", {}, h("b", {}, "Rescue-System starten"), "Vom Ventoy-Stick mit dieser ISO booten, im Browser ", code("http://<IP>:8787"), " öffnen (IP steht auf dem Bildschirm)."),
        h("li", {}, h("b", {}, "Backup-Ziel anlegen"), "Unter „Einstellungen“ → Backup-Ziele → „Ziel hinzufügen“ (Freigabe, SFTP, S3 oder eingebundene Platte), „Verbindung testen“. Liegt dort ein Repository mit anderem Passwort, trägst du Backup-Passwort oder Notfallschlüssel ein. Danach erscheinen alle Backups unter „Wiederherstellen“."),
        h("li", {}, h("b", {}, "Stick-Konfiguration zurückspielen"), "„Wiederherstellen“ → Backup wählen → nur „Unraid-Stick“ → Ziel auf den eingebundenen neuen Stick setzen (z. B. ", code("/mnt/ub/UNRAID"), ")."),
        h("li", {}, h("b", {}, "Unraid starten"), "Mit dem neuen Stick booten. Array-Zuordnung, Netzwerk, Shares, Benutzer und Plugins sind wieder da. Array starten."),
        h("li", {}, h("b", {}, "Appdata & VMs zurückholen"), "Dieses Programm als Docker-Container wieder starten (Template ist im Stick-Backup) und Appdata, VM-Definitionen und ggf. VM-Disks wiederherstellen – oder bereits im Rescue-System auf einen Cache-Pool."),
        h("li", {}, h("b", {}, "Container neu erstellen"), "Docker aktivieren → Apps → „Previous Apps“ → alle Container auswählen und installieren. Sie nutzen die wiederhergestellten Templates und Appdata."),
        h("li", {}, h("b", {}, "VM-Dienst aktivieren"), "Falls libvirt.img zurückgespielt wurde, sind alle VMs sofort wieder da."))),
      h("div", { class: "notice info", style: "margin-top:16px" }, h("b", {}, "Unraid auf interner Boot-Platte (NVMe/SSD, ab Unraid 7.3): "),
        "Gesichert wird genauso (Quelle „Unraid-Boot“). Zurückgespielt wird die Konfiguration aber auf einen ", h("b", {}, "temporären USB-Stick"), ", der mit dem Unraid USB Creator erstellt wurde: Stick-Konfiguration wiederherstellen → vom Stick booten → in Unraid unter ",
        h("i", {}, "Einstellungen → Onboarding-Assistent"), " wieder auf interne Boot-Platte umstellen. Die Lizenz bleibt dabei erhalten (Schlüssel liegt im Backup). Eine interne Boot-Platte lässt sich aus dem Rescue-System nicht direkt beschreiben."),
      h("div", { class: "notice warn" }, h("b", {}, "Lizenz: "), "Die Unraid-Lizenz ist an die GUID des Sticks gebunden. Ein neuer Stick braucht eine Lizenzübertragung (einmal pro Jahr kostenlos über das Unraid-Konto). Wird der alte Stick repariert/geklont, bleibt die ", code("Pro.key"), " aus dem Backup gültig."),
      h("div", { class: "notice warn" }, h("b", {}, "Parity: "), "Schreibe nie direkt auf Array-Disks (/dev/sdX) aus dem Rescue-System. Nur Stick, Cache-Pools und Backup-Laufwerke. Daten auf Array-Disks erst nach dem Array-Start aus Unraid heraus zurückspielen."));
  },
};



/* ---------------------------------------------------------------- Quellen, Zeitpläne und Ziele (Übersicht) */
const DAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
function schedText(sc) {
  if (!sc) return "";
  const d = sc.days.length === 7 ? "täglich" : sc.days.map((x) => DAYS[x]).join(", ");
  return `${d} ${sc.time}`;
}
// Was wird nicht (mehr) automatisch gesichert? Bewusste Entscheidungen lassen sich abhaken.
function gapsView(gaps, inv, pv) {
  if (!gaps.length) return null;
  const rows = new Map([...((pv && pv.containers) || []), ...((pv && pv.vms) || [])].map((r) => [r.key, r]));
  const of = (reason) => gaps.filter((g) => g.reason === reason);
  const accept = (list) => h("button", { class: "btn sm", title: "Nicht mehr darauf hinweisen", onclick: guard(async () => { await api("POST", "gaps/ok", { keys: list.map((g) => g.key) }); render(); }) }, "So ist es gewollt");
  const box = (cls, title, text, list, ...actions) => list.length ? h("div", { class: "notice gap " + cls }, h("b", {}, title), h("div", { class: "muted" }, text),
    h("div", { style: "margin:10px 0" }, nameChips(list.map((g) => ({ name: g.label + (cls === "bad" ? (g.last ? ` · ${fmtAgo(g.last)}` : " · noch nie") : ""), icon: (rows.get(g.key) || {}).icon || "" })), 14)),
    actions.length ? h("div", { class: "row" }, actions) : null) : null;
  const n = (list, one, many) => (list.length === 1 ? one : `${list.length} ${many}`);
  const stale = of("stale"), off = of("off"), manual = of("manual"), sched = of("schedule"), target = of("target");
  return h("div", {},
    box("bad", n(stale, "Eine Quelle wurde beim letzten geplanten Lauf nicht gesichert", "Quellen wurden beim letzten geplanten Lauf nicht gesichert"), "Im Protokoll steht, woran es lag. Beim nächsten erfolgreichen Lauf verschwindet der Hinweis.", stale,
      h("a", { class: "btn sm", href: "#log" }, "Protokoll öffnen")),
    target.length ? h("div", { class: "notice warn" }, `Nicht erreichbar: ${target.map((g) => g.label).join(", ")}. Ob dort alles aktuell gesichert ist, lässt sich gerade nicht prüfen.`) : null,
    sched.length ? h("div", { class: "notice warn" }, h("b", {}, "Es ist kein automatischer Zeitplan aktiv"), h("div", { class: "muted", style: "margin-bottom:10px" }, "Gesichert wird nur, wenn du selbst auf „Jetzt sichern“ klickst."),
      h("div", { class: "row" }, h("a", { class: "btn sm primary", href: "#settings" }, "Zeitplan einrichten"), accept(sched))) : null,
    box("warn", n(off, "Eine Quelle wird nicht gesichert", "Quellen werden nicht gesichert"), "Sie sind ausgeschaltet und fehlen in jedem Backup.", off,
      h("button", { class: "btn sm primary", onclick: guard(async () => { S.config = await api("POST", "plans/enabled", { keys: off.map((g) => g.key), on: true }); render(); }) }, off.length === 1 ? "Einschalten" : "Alle einschalten"), accept(off)),
    box("warn", n(manual, "Eine Quelle wird nur manuell gesichert", "Quellen werden nur manuell gesichert"), "Sie haben keinen aktiven Zeitplan. Ändern kannst du das unten in der Liste.", manual, accept(manual)));
}
async function savePlans(patch, wanted) {      // wanted: Zeilen, die bewusst nur noch manuell laufen
  S.config = await api("PUT", "config", patch);
  if (wanted) await api("POST", "gaps/ok", { keys: wanted });
  S.status = await get("status");
  render();
}
function sourcesView(pv, cfg, st, inv) {
  const targets = cfg.targets || [], scheds = pv.schedules;
  const plans = JSON.parse(JSON.stringify(cfg.plans || {}));
  const schedById = new Map(scheds.map((x) => [x.id, x]));
  const tChips = (r) => {
    const names = r.targets ? r.targets.map((id) => (targets.find((t) => t.id === id) || { name: id }).name) : ["alle Ziele"];
    return h("button", { class: "chipbtn", title: "Ziele ändern", onclick: () => editTargets([r], r.label) }, ...names.map((n) => h("span", { class: "chip" }, n)),
      r.inherited ? h("span", { class: "muted", style: "font-size:11.5px" }, "übernommen") : null);
  };
  const schedSelect = (r) => {
    const canInherit = r.kind === "container" || r.kind === "vm";
    const parentLabel = r.kind === "container" ? "Appdata" : "VM-Quelle";
    const sel = h("select", { class: "sm", onchange: (e) => {
      const v = e.target.value;
      if (v === "inherit") delete plans[r.key];
      else plans[r.key] = { schedule: v, targets: (plans[r.key] || {}).targets || (r.own || !canInherit ? r.targets : r.targets) || null };
      guard(() => savePlans({ plans }, v === "off" ? [r.key] : null))();
    } },
      canInherit ? h("option", { value: "inherit", selected: !r.own }, `Wie ${parentLabel}`) : null,
      scheds.map((x) => h("option", { value: x.id, selected: (r.own || !canInherit) && r.schedule === x.id }, x.name + (x.enabled ? "" : " (aus)") + " · " + schedText(x))),
      h("option", { value: "off", selected: (r.own || !canInherit) && r.schedule === "off" }, "Nur manuell"));
    return sel;
  };
  const canInherit = (r) => r.kind === "container" || r.kind === "vm";
  const editTargets = (rows, label) => modal((box, close) => {
    const r = rows[0], one = rows.length === 1;
    let mode = one && r.targets ? "some" : "all", pick = new Set((one && r.targets) || targets.map((t) => t.id));
    const list = h("div", { class: "chips", style: "margin:10px 0" }, targets.map((t) => h("label", { class: "chip", style: "cursor:pointer;gap:8px" },
      h("input", { type: "checkbox", checked: pick.has(t.id), onchange: (e) => { e.target.checked ? pick.add(t.id) : pick.delete(t.id); mode = "some"; box.querySelectorAll("input[name=tm]")[1].checked = true; } }), t.name)));
    box.append(h("h2", {}, "Ziele für " + label),
      h("p", { class: "muted" }, "Wohin sollen die Backups gehen?"),
      h("label", { class: "switch" }, h("input", { type: "radio", name: "tm", checked: mode === "all", onchange: () => { mode = "all"; } }), h("div", {}, "Alle Ziele", h("small", {}, "auch später hinzugefügte"))),
      h("label", { class: "switch", style: "margin-top:10px" }, h("input", { type: "radio", name: "tm", checked: mode === "some", onchange: () => { mode = "some"; } }), h("div", {}, "Nur diese Ziele:")), list,
      h("div", { class: "row" }, one && canInherit(r) && r.own ? h("button", { class: "btn", onclick: () => { delete plans[r.key]; close(); guard(() => savePlans({ plans }))(); } }, "Übernehmen") : null,
        h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
        h("button", { class: "btn primary", onclick: () => {
          const tg = mode === "all" ? null : [...pick];
          if (mode === "some" && !tg.length) return toast("Mindestens ein Ziel wählen", true);
          for (const x of rows) plans[x.key] = { schedule: x.schedule, targets: tg };
          close(); guard(() => savePlans({ plans }))();
        } }, "Speichern")));
  });
  const switchRows = async (keys, on) => {
    S.config = await api("POST", "plans/enabled", { keys, on });
    S.status = await get("status");
    render();
  };
  const toggleRow = (r) => guard(async () => {
    await switchRows([r.key], !r.enabled);
  });
  const bulk = S.bulk;                                     // null = normaler Modus, sonst Set der gewählten Zeilen
  const picked = new Map();                                // key -> Zeile (nur wählbare, sichtbare Zeilen)
  const lastSlots = [];
  const barCount = h("b", {});
  const syncBar = () => { barCount.textContent = `${bulk.size} ausgewählt`; bulkBar.querySelectorAll("[data-needs]").forEach((el) => { el.disabled = !bulk.size; }); };
  const selected = () => [...bulk].map((k) => picked.get(k)).filter(Boolean);
  const setEnabled = guard(async (on) => {
    await switchRows(selected().map((r) => r.key), on);
  });
  const row = (r) => {
    const locked = !!r.missing || (bulk && r.kind === "rest");
    const state = r.state ? h("span", { class: "pill " + (r.state === "running" ? "ok" : ""), style: "margin-left:8px" }, r.state === "running" ? "läuft" : r.state === "exited" || r.state === "shut off" ? "aus" : r.state === "created" ? "nie gestartet" : r.state === "paused" ? "pausiert" : r.state) : null;
    const tg = h("div", { class: "tg" + (r.enabled ? " on" : ""), title: locked ? "Ordner nicht gefunden" : r.enabled ? "Ausschalten" : "Einschalten", onclick: locked ? null : toggleRow(r) });
    if (locked) tg.style.opacity = ".4";
    let lead = tg;
    if (bulk) {
      if (locked) lead = h("span", {});
      else {
        picked.set(r.key, r);
        lead = h("input", { type: "checkbox", class: "bulkcb", "aria-label": r.label + " auswählen", checked: bulk.has(r.key),
          onchange: (e) => { e.target.checked ? bulk.add(r.key) : bulk.delete(r.key); syncBar(); } });
      }
    }
    const last = h("small", { class: "last" });
    lastSlots.push([r, last]);
    const ava = r.kind === "container" || r.kind === "vm" ? h("span", { class: "ava" + (r.kind === "vm" ? " vm" : "") }, r.icon ? h("img", { src: r.icon, alt: "", loading: "lazy", referrerpolicy: "no-referrer",
      onerror: (e) => { e.target.remove(); } }) : null, (r.label || "?").slice(0, 1).toUpperCase()) : null;
    return h("div", { class: "item" + (r.enabled ? "" : " off") }, lead,
      h("div", { class: "nmw" }, ava, h("div", { class: "nm" }, h("b", {}, r.label), state, h("small", {}, [r.sub, r.size != null && r.dirs && !r.missing ? fmtBytes(r.size) : "", r.missing ? "Ordner nicht gefunden" : "", (r.other && r.other.length) ? "weitere Daten nicht enthalten: " + r.other.join(", ") : ""].filter(Boolean).join(" · ")), last)),
      r.enabled ? schedSelect(r) : h("span", { class: "muted" }, "—"),
      r.enabled ? tChips(r) : h("span", { class: "muted" }, ""));
  };
  const section = (title, hint, rows, head) => rows.length ? h("div", {}, h("div", { class: "sec-h" }, h("h2", { style: "margin:0;font-size:18px" }, title), hint ? h("span", { class: "muted" }, hint) : null), h("div", { class: "card list" }, rows)) : null;
  const sys = pv.items.filter((r) => r.exists || r.enabled).map((r) => row(r));
  const conts = pv.containers.filter((r) => !r.no_data || r.kind === "rest" && r.all_dirs.length).map((r) => row(r));
  const vms = pv.vms.filter((r) => !r.no_data).map((r) => row(r));
  // Plugins liegen auf dem Boot-Medium: sie folgen der Quelle „flash“ (Zeitplan, Ziele, letzte Sicherung)
  const flash = pv.items.find((r) => r.item === "flash");
  const plugins = ((inv && inv.plugins) || []).map((n) => {
    const on = !!(flash && flash.enabled), pic = (inv.plugin_icons || {})[n];
    const last = h("small", { class: "last" });
    if (flash) lastSlots.push([flash, last]);
    const tg = h("div", { class: "tg" + (on ? " on" : ""), title: "folgt der Unraid-Konfiguration" });
    tg.style.opacity = ".4";
    const sched = flash && (flash.schedule === "off" ? "Nur manuell" : (schedById.get(flash.schedule) || {}).name);
    return h("div", { class: "item" + (on ? "" : " off") }, bulk ? h("span", {}) : tg,
      h("div", { class: "nmw" }, h("span", { class: "ava" }, pic ? h("img", { src: pic, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (e) => { e.target.remove(); } }) : null, n.slice(0, 1).toUpperCase()),
        h("div", { class: "nm" }, h("b", {}, n), h("small", {}, "Teil der Unraid-Konfiguration"), last)),
      h("span", { class: "muted" }, on ? sched || "" : "—"),
      on ? h("span", { class: "chips" }, (flash.targets ? flash.targets.map((id) => (targets.find((t) => t.id === id) || { name: id }).name) : ["alle Ziele"]).map((x) => h("span", { class: "chip" }, x))) : h("span", {}));
  });
  const scheduleSummary = h("div", { class: "muted", style: "margin:6px 2px 0;font-size:12.5px" }, "Zeitpläne: ", scheds.map((x) => `${x.name}: ${x.enabled ? schedText(x) : "aus"}${x.next ? " (nächster Lauf " + fmtDate(x.next) + ")" : ""}`).join(" · "), " – bearbeiten unter Einstellungen → Zeitpläne.");
  // letzte Sicherung je Zeile (aus den Snapshots; wird nachgeladen, damit ein langsames Ziel die Seite nicht aufhält)
  const newest = (a, b) => (!a ? b : !b ? a : a.time >= b.time ? a : b);
  const lastOf = (l, r) => {
    if (r.kind === "item") return Object.entries(l.dirs).filter(([k]) => k.startsWith(r.item + "/")).reduce((m, [, v]) => newest(m, v), l.full[r.item]);
    const per = (r.dirs.length ? r.dirs : r.all_dirs).map((d) => newest(l.full[r.item], l.dirs[r.item + "/" + d]));
    return per.length && per.every(Boolean) ? per.reduce((a, b) => (a.time <= b.time ? a : b)) : null;       // ältester Stand zählt
  };
  const fillLast = (l) => lastSlots.forEach(([r, el]) => {
    if (r.dirs && !r.all_dirs.length) return;
    const v = lastOf(l, r);
    el.textContent = v ? `Zuletzt gesichert ${fmtAgo(v.time)} · ${v.target}` : Object.keys(l.errors || {}).length ? "Letzte Sicherung unbekannt (Ziel nicht erreichbar)" : "Noch nie gesichert";
    el.title = v ? fmtDate(v.time) : "";
    el.classList.toggle("never", !v && r.enabled);
  });
  if (S.last) fillLast(S.last);
  get("lastbackups").then((l) => { S.last = l; fillLast(l); }).catch(() => { /* Anzeige ist optional */ });

  let bulkBar = null;
  if (bulk) {
    [...bulk].forEach((k) => { if (!picked.has(k)) bulk.delete(k); });
    const needSel = (el) => { el.dataset.needs = "1"; return el; };
    const schedBulk = needSel(h("select", { class: "sm", onchange: (e) => {
      const v = e.target.value;
      if (!v) return;
      for (const r of selected()) {
        if (v === "inherit") { if (canInherit(r)) delete plans[r.key]; }
        else plans[r.key] = { schedule: v, targets: r.targets || null };
      }
      const keys = selected().map((r) => r.key);
      guard(() => savePlans({ plans }, v === "off" ? keys : null))();
    } }, h("option", { value: "" }, "Zeitplan setzen …"), h("option", { value: "inherit" }, "Wie die Quelle"),
      scheds.map((x) => h("option", { value: x.id }, x.name + (x.enabled ? "" : " (aus)"))), h("option", { value: "off" }, "Nur manuell")));
    bulkBar = h("div", { class: "card bulkbar" }, barCount,
      h("button", { class: "btn sm", onclick: () => { picked.forEach((_, k) => bulk.add(k)); render(); } }, "Alle"),
      h("button", { class: "btn sm", onclick: () => { bulk.clear(); render(); } }, "Keine"),
      h("span", { class: "spacer" }), schedBulk,
      needSel(h("button", { class: "btn sm", onclick: () => editTargets(selected(), `${bulk.size} Quellen`) }, "Ziele …")),
      needSel(h("button", { class: "btn sm", onclick: () => setEnabled(true) }, "Einschalten")),
      needSel(h("button", { class: "btn sm", onclick: () => setEnabled(false) }, "Ausschalten")),
      h("button", { class: "btn sm primary", onclick: () => { S.bulk = null; render(); } }, "Fertig"));
    syncBar();
  }
  return h("div", {},
    bulk ? null : h("div", { class: "row", style: "justify-content:flex-end;margin-top:14px" },
      h("button", { class: "btn sm", onclick: () => { S.bulk = new Set(); render(); } }, "Mehrere bearbeiten")),
    section("System", "Das Wichtigste für eine Neuinstallation", sys),
    pv.appdata ? h("div", { class: "sec-h" }, h("h2", { style: "margin:0;font-size:18px" }, `Docker-Container`), h("span", { class: "muted" }, "Appdata: ", h("b", {}, pv.appdata.enabled ? "aktiv" : "aus"))) : null,
    conts.length ? h("div", { class: "card list" }, conts) : pv.appdata ? h("div", { class: "card muted" }, "Keine Container mit Daten in appdata gefunden.") : null,
    vms.length ? section("Virtuelle Maschinen", null, vms) : null,
    section(`Plugins (${plugins.length})`, "Werden mit der Unraid-Konfiguration gesichert", plugins),
    scheduleSummary, bulkBar);
}

/* ---------------------------------------------------------------- Protokoll */
const KIND_LABEL = { backup: "Backup", restore: "Wiederherstellung", verify: "Prüfung", restoretest: "Restore-Test" };
PAGES.log = async () => {
  const list = await get("history");
  const box = h("div", {});
  const stateTxt = (e) => e.state === "done" ? (e.warnings ? h("span", { class: "pill warn" }, e.warnings + " Warnung" + (e.warnings === 1 ? "" : "en")) : h("span", { class: "pill ok" }, "OK"))
    : e.state === "cancelled" ? h("span", { class: "pill" }, "abgebrochen") : h("span", { class: "pill bad" }, "Fehler");
  let only = "all", open = null;
  const draw = () => {
    const rows = list.filter((e) => only === "all" || e.state === "error" || e.warnings);
    box.replaceChildren(
      rows.length ? h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Zeit", "Art", "Dauer", "Neu gespeichert", "Ergebnis"].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((e) => h("tr", { class: "click" + (open === e.id ? " sel" : ""), onclick: () => { open = open === e.id ? null : e.id; draw(); showDetail(e.id); } },
          h("td", {}, h("b", {}, fmtDate(new Date(e.started * 1000).toISOString())), h("div", { class: "muted" }, e.title)),
          h("td", {}, KIND_LABEL[e.kind] || e.kind),
          h("td", {}, fmtDur(e.finished - e.started)),
          h("td", {}, e.bytes ? fmtBytes(e.bytes) : "—"),
          h("td", {}, stateTxt(e), e.state === "error" ? h("div", { class: "muted", style: "font-size:12.5px;max-width:320px" }, (e.error || "").slice(0, 120)) : null)))))) :
        h("div", { class: "empty" }, "Noch keine Einträge. Hier erscheint jedes Backup, jede Wiederherstellung und jeder Test."),
      detail);
  };
  const detail = h("div", {});
  const showDetail = guard(async (id) => {
    if (open !== id) { detail.replaceChildren(); return; }
    const e = await get("history?id=" + encodeURIComponent(id));
    detail.replaceChildren(h("div", { class: "sec-h", style: "margin:24px 0 10px" }, h("h2", { style: "margin:0" }, `${KIND_LABEL[e.kind] || e.kind} vom ${fmtDate(new Date(e.started * 1000).toISOString())}`)),
      ...(e.error ? [h("div", { class: "notice bad" }, e.error)] : []),
      h("div", { class: "logbox" }, e.log.map((l) => h("div", { class: l.level === "warn" ? "w" : l.level === "error" ? "e" : "" },
        h("span", { class: "t" }, new Date(l.t * 1000).toLocaleTimeString("de-DE")), l.msg))));
  });
  draw();
  return h("div", {}, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Protokoll"), h("p", {}, "Alles, was der Server getan hat – Backups, Prüfungen, Wiederherstellungen.")),
    h("select", { style: "width:auto", onchange: (e) => { only = e.target.value; draw(); } }, h("option", { value: "all" }, "Alle Ereignisse"), h("option", { value: "problems" }, "Nur Fehler & Warnungen"))), box);
};

/* ---------------------------------------------------------------- Notfallblatt */
async function printEmergencySheet() {
  const r = await api("POST", "crypto/emergency", { action: "sheet", confirm: true });
  let root = $("#print-root");
  if (!root) { root = h("div", { id: "print-root" }); document.body.append(root); }
  const close = () => { root.replaceChildren(); document.body.classList.remove("printing"); };
  root.replaceChildren(h("div", { class: "print-back" }, h("div", { class: "print-sheet" },
    h("h2", {}, `Unraid Backup Manager – Notfallblatt für „${r.host}“`),
    h("p", { class: "muted" }, `Erstellt am ${new Date(r.date).toLocaleDateString("de-DE")}${r.unraid_version ? " · Unraid " + r.unraid_version : ""}. Sicher aufbewahren – nicht nur auf dem Server.`),
    h("h3", {}, "Notfallschlüssel"),
    r.key ? h("div", { class: "keybox" }, r.key) : h("div", { class: "notice warn" }, "Es wurde noch kein Notfallschlüssel erzeugt (Einstellungen → Verschlüsselung)."),
    h("h3", { style: "margin-top:20px" }, "Backup-Ziele"),
    r.targets.length ? h("ul", {}, r.targets.map((t) => h("li", {}, h("b", {}, t.name), " – ", t.where))) : h("p", {}, "Noch kein Ziel eingerichtet."),
    h("h3", { style: "margin-top:20px" }, "Wiederherstellung in vier Schritten"),
    h("ol", {}, h("li", {}, "Neuen Unraid-Stick erstellen (bei interner Boot-Platte: einen temporären Stick), Lizenz im Unraid-Konto übertragen."), h("li", {}, "Vom Rescue-Stick booten (oder Docker-Container neu starten) und das Ziel unter „Einstellungen → Backup-Ziele“ eintragen."),
      h("li", {}, "Bei „anderes Passwort“ den ", h("b", {}, "Notfallschlüssel"), " als Passwort eingeben."), h("li", {}, "Stick-Konfiguration, danach Appdata und VMs wiederherstellen. Bei interner Boot-Platte: in Unraid Einstellungen → Onboarding-Assistent → auf interne Boot-Platte umstellen.")),
    h("p", { class: "muted", style: "margin-top:16px" }, "Ohne dieses Programm: restic (restic.net) auf einem beliebigen Rechner – restic -r <Ziel>/unraid-backup-restic snapshots; Passwort = Notfallschlüssel."),
    h("div", { class: "row noprint", style: "margin-top:18px" }, h("button", { class: "btn primary", onclick: () => { document.body.classList.add("printing"); window.print(); } }, "Drucken"),
      h("button", { class: "btn", onclick: close }, "Schließen")))));
}

/* ---------------------------------------------------------------- Einrichtungsassistent */
const WIZ = { step: 0, key: null, keyOk: false, target: null, form: null, tested: false, items: null, sched: { time: "03:00", enabled: true } };
PAGES.setup = async () => {
  const items = WIZ.items || (WIZ.items = (await get("items")).map((i) => ({ id: i.id, label: i.label, hint: i.hint, enabled: i.enabled, exists: i.exists, path: i.path })));
  const steps = ["Willkommen", "Notfallschlüssel", "Ziel", "Auswahl", "Fertig"];
  const body = h("div", {}), foot = h("div", { class: "row", style: "margin-top:24px" });
  const next = (n) => { WIZ.step = n; render(); };
  const skip = () => { try { localStorage.setItem(SETUP_SKIP, "1"); } catch (e) { /* egal */ } go("dashboard"); };
  const nextBtn = (label, fn, disabled) => h("button", { class: "btn primary", disabled: !!disabled, onclick: guard(fn) }, label);
  const back = WIZ.step ? h("button", { class: "btn", onclick: () => next(WIZ.step - 1) }, "Zurück") : null;
  if (WIZ.step === 0) {
    body.append(h("h1", {}, "Willkommen bei Unraid Backup Manager"),
      h("p", { class: "muted" }, "In wenigen Minuten ist dein Server geschützt – verschlüsselt, mit Versionen, auf ein oder mehrere Ziele. Dazu brauchst du: einen Ort für die Backups (NAS, Platte, SFTP, S3) und fünf Minuten."),
      S.status && S.status.auth
        ? h("div", { class: "notice info" }, "🔒 Die Oberfläche ist durch ein Passwort geschützt.")
        : h("div", { class: "notice warn" }, "Die Oberfläche ist ohne Anmeldung erreichbar. Ein Passwort setzt du später unter Einstellungen → „Zugang zur Oberfläche“ (oder mit der Container-Variable ", h("code", {}, "UB_PASSWORD"), "). Nicht ohne HTTPS ins Internet stellen."),
      h("ol", { class: "steps" }, h("li", {}, h("b", {}, "Notfallschlüssel"), "Damit kommst du auch nach einem Totalausfall an deine Backups."),
        h("li", {}, h("b", {}, "Backup-Ziel"), "Wohin gesichert wird."), h("li", {}, h("b", {}, "Auswahl & Zeitplan"), "Was und wann.")));
    foot.append(h("a", { class: "muted", href: "#", onclick: (e) => { e.preventDefault(); skip(); } }, "Überspringen"), h("span", { class: "spacer" }), nextBtn("Los geht’s", async () => next(1)));
  } else if (WIZ.step === 1) {
    body.append(h("h1", {}, "Dein Notfallschlüssel"),
      h("p", { class: "muted" }, "Das Backup-Passwort wird automatisch erzeugt und liegt auf dem Server. Geht der Server samt Konfiguration verloren, brauchst du diesen Schlüssel, um deine Backups zu öffnen."));
    const keyBox = h("div", {});
    const drawKey = () => keyBox.replaceChildren(WIZ.key
      ? h("div", {}, h("div", { class: "keybox" }, WIZ.key),
        h("div", { class: "row", style: "margin:14px 0" }, h("button", { class: "btn", onclick: guard(printEmergencySheet) }, "Notfallblatt drucken"),
          h("button", { class: "btn", onclick: () => { navigator.clipboard && navigator.clipboard.writeText(WIZ.key); toast("Kopiert"); } }, "Kopieren")),
        h("div", { class: "notice warn" }, "Bewahre ihn ", h("b", {}, "nicht nur auf dem Server"), " auf – Passwortmanager, Ausdruck im Safe, Stick. Ohne Backup-Passwort ", h("u", {}, "und"), " Schlüssel sind die Backups für immer unlesbar."),
        h("label", { class: "switch" }, h("input", { type: "checkbox", checked: WIZ.keyOk, onchange: (e) => { WIZ.keyOk = e.target.checked; okBtn.disabled = !WIZ.keyOk; } }), h("div", {}, "Ich habe den Notfallschlüssel an einem sicheren Ort gespeichert")))
      : h("button", { class: "btn primary", onclick: guard(async () => { const r = await api("POST", "crypto/emergency", {}); WIZ.key = r.key; S.status = await get("status"); drawKey(); }) }, "Notfallschlüssel erzeugen"));
    const okBtn = nextBtn("Weiter", async () => next(2), !WIZ.keyOk);
    drawKey(); body.append(keyBox);
    foot.append(back, h("span", { class: "spacer" }), okBtn);
    if (S.status && S.status.emergency_key && !WIZ.key) {      // schon erzeugt (z. B. Seite neu geladen)
      keyBox.replaceChildren(h("div", { class: "notice info" }, "✔ Es gibt bereits einen Notfallschlüssel. Du findest ihn jederzeit unter Einstellungen → Verschlüsselung."));
      okBtn.disabled = false;
    }
  } else if (WIZ.step === 2) {
    if (!WIZ.form) {
      const have = ((await get("config")).targets || [])[0];     // vorhandenes (aus dem alten Einzelziel übernommenes) Ziel vorbefüllen
      WIZ.form = targetForm(Object.assign(TARGET_TPL(), have || { name: "Mein Backup-Ziel" }));
    }
    const f = WIZ.form;
    body.append(h("h1", {}, "Wohin sichern?"), h("p", { class: "muted" }, "Am besten auf ein anderes Gerät oder in die Cloud. Weitere Ziele kannst du später ergänzen."), f.body, f.result,
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "btn", onclick: f.test }, "Verbindung testen")));
    foot.append(back, h("span", { class: "spacer" }), nextBtn("Ziel speichern & weiter", async () => {
      const chk = await api("POST", "target/test", { target: f.t });        // prüft Eingaben und Verbindung
      if (chk.repo === "wrong-password" && !f.t.repo_password) throw new Error("Dort liegt ein Repository mit anderem Passwort – bitte Passwort oder Notfallschlüssel eintragen (Verbindung testen).");
      S.config = await api("PUT", "config", { targets: [f.t] });
      S.status = await get("status"); WIZ.form = null; next(3);
    }));
  } else if (WIZ.step === 3) {
    body.append(h("h1", {}, "Was soll gesichert werden?"), h("p", { class: "muted" }, "Das ist die empfohlene Auswahl. Einzelheiten (Ordner ausnehmen, andere Zeiten) stellst du später ein."),
      h("div", { class: "card", style: "padding:6px 18px" }, items.map((i) => h("label", { class: "switch", style: "padding:12px 0;border-top:1px solid var(--line);" + (i.exists ? "" : "opacity:.5") },
        h("input", { type: "checkbox", checked: i.enabled && i.exists, disabled: !i.exists, onchange: (e) => { i.enabled = e.target.checked; } }),
        h("div", {}, h("b", {}, i.label), h("small", {}, i.exists ? i.hint : i.path + " – nicht gefunden"))))),
      h("div", { class: "grid", style: "grid-template-columns:1fr 1fr;margin-top:18px" },
        h("label", { class: "switch" }, h("input", { type: "checkbox", checked: WIZ.sched.enabled, onchange: (e) => { WIZ.sched.enabled = e.target.checked; } }), h("div", {}, "Automatisch sichern", h("small", {}, "Täglich zur gewählten Uhrzeit"))),
        h("div", { class: "field" }, h("label", { class: "f" }, "Uhrzeit"), h("input", { type: "time", value: WIZ.sched.time, oninput: (e) => { WIZ.sched.time = e.target.value; } }))));
    foot.append(back, h("span", { class: "spacer" }), nextBtn("Weiter", async () => {
      const cfg = await get("config");
      cfg.items = cfg.items.map((c) => { const w = items.find((i) => i.id === c.id); return w ? Object.assign(c, { enabled: w.enabled }) : c; });
      S.config = await api("PUT", "config", { items: cfg.items, schedule: Object.assign(cfg.schedule, { enabled: WIZ.sched.enabled, time: WIZ.sched.time, days: [0, 1, 2, 3, 4, 5, 6] }) });
      next(4);
    }));
  } else {
    const t = (S.status.targets || [])[0];
    body.append(h("h1", {}, "Fast geschafft"),
      h("div", { class: "grid g2", style: "margin:16px 0" },
        h("div", { class: "card" }, h("h3", {}, "Zusammenfassung"), h("p", {}, "✔ Notfallschlüssel erzeugt"), h("p", {}, "✔ Ziel: " + (t ? t.name : "—")), h("p", {}, `✔ ${items.filter((i) => i.enabled && i.exists).length} Quellen · ${WIZ.sched.enabled ? "täglich " + WIZ.sched.time : "nur manuell"}`)),
        h("div", { class: "card" }, h("h3", {}, "Danach"), h("p", {}, "1. Erstes Backup starten"), h("p", {}, "2. Eine Datei probeweise zurückholen (Wiederherstellen)"), h("p", {}, "3. Restore-Test einplanen (Einstellungen)"))),
      h("div", { class: "notice info" }, "Ein Backup ist erst dann etwas wert, wenn du eine Wiederherstellung einmal gesehen hast."));
    foot.append(back, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: () => { WIZ.step = 0; go("dashboard"); } }, "Zur Übersicht"),
      nextBtn("Erstes Backup starten", async () => { WIZ.step = 0; await startBackup(); go("dashboard"); }));
  }
  return h("div", { class: "wiz" }, h("div", { class: "prog" }, steps.map((_, i) => h("i", { class: i <= WIZ.step ? "d" : "" }))),
    h("div", { class: "mini muted", style: "margin-bottom:8px" }, `Schritt ${WIZ.step + 1} von ${steps.length} · ${steps[WIZ.step]}`),
    h("div", { class: "card", style: "padding:30px" }, body, foot));
};

const TARGET_TPL = () => ({ id: "", name: "", kind: "folder", enabled: true, path: "/mnt/user/backups", host: "", share: "", subpath: "", user: "", password: "", smb_version: "",
      endpoint: "", bucket: "", prefix: "unraid-backup", region: "", https: true, access_key: "", secret_key: "", port: 22, auth: "password", key: "", host_key: "" });

/* Formular für ein Backup-Ziel (Dialog in den Einstellungen und Schritt im Einrichtungsassistenten) */
function targetForm(orig) {
  const t = JSON.parse(JSON.stringify(orig));
  const body = h("div", {}), result = h("div", { style: "margin-top:10px" }), hkBox = h("div", {});
  const field = (label, input) => h("div", { class: "field" }, h("label", { class: "f" }, label), input);
  const draw = () => {
    const net = t.kind === "smb" || t.kind === "nfs";
    body.replaceChildren(
      h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
        field("Name", h("input", { type: "text", value: t.name, placeholder: "z. B. NAS im Büro", oninput: (e) => { t.name = e.target.value; } })),
        field("Art", h("select", { onchange: (e) => {
          t.kind = e.target.value;
          if (t.kind === "sftp" && t.path === "/mnt/user/backups") t.path = "unraid-backup";
          if (t.kind === "folder" && !String(t.path).startsWith("/")) t.path = "/mnt/user/backups";
          draw(); } },
          [["folder", "Ordner / Laufwerk (z. B. USB)"], ["smb", "Netzwerk-Freigabe (SMB)"], ["nfs", "Netzwerk-Freigabe (NFS)"], ["sftp", "SFTP-Server (z. B. Hetzner Storage Box)"], ["s3", "S3-Speicher (Wasabi, Backblaze, AWS …)"]].map(([v, l]) => h("option", { value: v, selected: t.kind === v }, l))))),
      t.kind === "folder" ? field("Ordner", h("div", { class: "row", style: "flex-wrap:nowrap" }, h("input", { type: "text", id: "tpath", value: t.path, oninput: (e) => { t.path = e.target.value; } }),
        h("button", { class: "btn", onclick: () => pickFolder(t.path, (v) => { t.path = v; $("#tpath").value = v; }) }, "Wählen")))
      : t.kind === "s3" ? h("div", {},
        h("div", { class: "grid", style: "grid-template-columns:2fr 1fr" },
          field("S3-Server", h("input", { type: "text", value: t.endpoint, placeholder: "s3.eu-central-003.backblazeb2.com", oninput: (e) => { t.endpoint = e.target.value; } })),
          field("Region (optional)", h("input", { type: "text", value: t.region, placeholder: "eu-central-1", oninput: (e) => { t.region = e.target.value; } }))),
        h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Bucket", h("input", { type: "text", value: t.bucket, oninput: (e) => { t.bucket = e.target.value; } })),
          field("Ordner im Bucket", h("input", { type: "text", value: t.prefix, placeholder: "unraid-backup", oninput: (e) => { t.prefix = e.target.value; } }))),
        h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Zugriffsschlüssel (Access Key)", h("input", { type: "text", autocomplete: "off", value: t.access_key, oninput: (e) => { t.access_key = e.target.value; } })),
          field("Geheimer Schlüssel (Secret Key)", h("input", { type: "password", autocomplete: "new-password", placeholder: t.has_secret_key ? "•••••••• (gespeichert)" : "", oninput: (e) => { t.secret_key = e.target.value; } }))),
        h("label", { class: "switch field" }, h("input", { type: "checkbox", checked: t.https !== false, onchange: (e) => { t.https = e.target.checked; } }),
          h("div", {}, "Verschlüsselte Verbindung (HTTPS)", h("small", {}, "Nur für einen eigenen Server im lokalen Netz abschalten.")))) 
      : t.kind === "sftp" ? h("div", {},
        h("div", { class: "grid", style: "grid-template-columns:2fr 1fr" },
          field("Server", h("input", { type: "text", value: t.host, placeholder: "u123456.your-storagebox.de", oninput: (e) => { t.host = e.target.value; t.host_key = ""; hkBox.replaceChildren(); } })),
          field("Port", h("input", { type: "number", value: t.port, oninput: (e) => { t.port = parseInt(e.target.value || "22", 10); t.host_key = ""; hkBox.replaceChildren(); } }))),
        h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Benutzer", h("input", { type: "text", autocomplete: "off", value: t.user, oninput: (e) => { t.user = e.target.value; } })),
          field("Ordner auf dem Server", h("input", { type: "text", value: t.path, placeholder: "unraid-backup", oninput: (e) => { t.path = e.target.value; } }))),
        field("Anmeldung", h("select", { onchange: (e) => { t.auth = e.target.value; draw(); } },
          h("option", { value: "password", selected: t.auth !== "key" }, "Passwort"), h("option", { value: "key", selected: t.auth === "key" }, "SSH-Schlüssel (ohne Passphrase)"))),
        t.auth === "key"
          ? field("Privater Schlüssel", h("textarea", { rows: 4, class: "mono", placeholder: t.has_key ? "(gespeichert – leer lassen zum Beibehalten)" : "-----BEGIN OPENSSH PRIVATE KEY-----", oninput: (e) => { t.key = e.target.value; } }))
          : field("Passwort", h("input", { type: "password", autocomplete: "new-password", placeholder: t.has_password ? "•••••••• (gespeichert)" : "", oninput: (e) => { t.password = e.target.value; } })),
        h("div", { class: "field" }, h("label", { class: "f" }, "Server-Identität"),
          h("button", { class: "btn", onclick: guard(async () => {
            const r = await api("POST", "target/hostkey", { host: t.host, port: t.port });
            hkBox.replaceChildren(
              h("div", { class: "notice warn" }, "Prüfe, ob diese Fingerabdrücke zu deinem Server passen (beim Anbieter oder auf dem Server mit ", h("code", {}, "ssh-keygen -lf /etc/ssh/ssh_host_*_key.pub"), "). Nur dann bestätigen – so wird verhindert, dass sich ein Fremder dazwischenschaltet."),
              ...r.keys.map((k) => h("div", { class: "mono", style: "font-size:12.5px;margin:4px 0" }, k.type + "  " + k.fingerprint)),
              h("button", { class: "btn primary", style: "margin-top:8px", onclick: () => { t.host_key = r.keys.map((k) => k.line).join("\n"); hkBox.replaceChildren(h("div", { class: "notice info" }, "✔ Server-Identität bestätigt und gespeichert.")); } }, "Fingerabdrücke stimmen – vertrauen"));
          }) }, t.host_key ? "Erneut prüfen" : "Server prüfen"),
          t.host_key ? h("span", { class: "pill ok", style: "margin-left:8px" }, "✔ bestätigt") : null,
          hkBox))
      : h("div", {},
        h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Server (IP oder Name)", h("input", { type: "text", value: t.host, placeholder: "192.168.1.20", oninput: (e) => { t.host = e.target.value; } })),
          field(t.kind === "nfs" ? "Export-Pfad" : "Freigabe", h("input", { type: "text", value: t.share, placeholder: t.kind === "nfs" ? "/mnt/user/backups" : "backups", oninput: (e) => { t.share = e.target.value; } }))),
        field("Unterordner in der Freigabe", h("input", { type: "text", value: t.subpath, placeholder: "unraid-backups", oninput: (e) => { t.subpath = e.target.value; } })),
        t.kind === "smb" ? h("div", { class: "grid", style: "grid-template-columns:1fr 1fr" },
          field("Benutzer (leer = Gast)", h("input", { type: "text", value: t.user, autocomplete: "off", oninput: (e) => { t.user = e.target.value; } })),
          field("Passwort", h("input", { type: "password", autocomplete: "new-password", placeholder: t.has_password ? "•••••••• (gespeichert)" : "", oninput: (e) => { t.password = e.target.value; } }))) : null));
  };
  draw();
  const test = guard(async () => {
    result.replaceChildren(h("span", { class: "muted" }, "Verbinde …"));
    try {
      const r = await api("POST", "target/test", { target: t });
      const repoTxt = { new: "Hier wird beim ersten Backup ein neues verschlüsseltes Repository angelegt.",
        created: "Ein neues, leeres verschlüsseltes Repository wurde angelegt.",
        exists: `Es liegt bereits ein Repository mit ${r.runs} Backup(s) dort – es wird weiterverwendet.`,
        "wrong-password": "Dort liegt ein Repository, das mit einem anderen Passwort verschlüsselt ist (z. B. von einer früheren Installation). Zum Öffnen wird das damalige Backup-Passwort oder der Notfallschlüssel benötigt." }[r.repo];
      result.replaceChildren(h("div", { class: "notice " + (r.repo === "wrong-password" ? "warn" : "info") }, "✔ Verbunden und beschreibbar. " + (r.free ? fmtBytes(r.free) + " frei. " : ""), repoTxt),
        r.repo === "wrong-password" ? h("div", { class: "field", style: "margin-top:10px" },
          h("label", { class: "f" }, "Passwort oder Notfallschlüssel des vorhandenen Repositories"),
          h("input", { type: "password", autocomplete: "off", placeholder: t.has_repo_password ? "•••••••• (gespeichert)" : "", oninput: (e) => { t.repo_password = e.target.value; } }),
          h("div", { class: "muted", style: "margin-top:4px;font-size:12.5px" }, "Dann erneut „Verbindung testen“. Das Passwort wird nur für dieses Ziel gespeichert.")) : null);
    } catch (e) { result.replaceChildren(h("div", { class: "notice bad" }, e.message)); }
  });
  return { t, body, result, test };
}

/* ---------------------------------------------------------------- restore confirm */
function confirmRestore(name, sel, encrypted) {
  modal((box, close) => {
    let typed = "", key = "";
    const go = h("button", { class: "btn danger solid", disabled: true, onclick: guard(async () => {
      await api("POST", "restore/start", { backup: name, items: sel, confirm: true, key: encrypted ? key : undefined });
      key = "";
      close(); S.dismissed = null; S.jobOpen = true; S.logNext = 0; S.logLines = []; pollJob();
    }) }, "Jetzt wiederherstellen");
    const upd = () => { go.disabled = typed.trim() !== "WIEDERHERSTELLEN" || (encrypted && !key.includes("AGE-SECRET-KEY-")); };
    const keyArea = h("textarea", { rows: 3, placeholder: "AGE-SECRET-KEY-1…", class: "mono", oninput: (e) => { key = e.target.value; upd(); } });
    box.append(h("h2", {}, "Wiederherstellung bestätigen"),
      h("div", { class: "notice warn" }, ({ rename: "Vorhandene Einträge gleichen Namens werden vorher umbenannt (.pre-restore-…).", overwrite: "Vorhandene Dateien im Ziel werden überschrieben.", changed: "Nur geänderte Dateien im Ziel werden ersetzt.", skip: "Vorhandene Dateien im Ziel bleiben unberührt." })[(sel[0] || {}).conflict] || "Vorhandene Dateien im Ziel werden überschrieben.", " Bei Container-Daten sollten die betroffenen Container vorher gestoppt sein."),
      h("table", {}, h("tbody", {}, sel.map((s) => h("tr", {}, h("td", {}, h("b", {}, s.id)), h("td", {}, h("code", {}, s.target)),
        h("td", {}, s.only.length ? "nur " + s.only.join(", ") : "alles"))))),
      encrypted ? h("div", { class: "field", style: "margin-top:16px" }, h("label", { class: "f" }, "🔒 Privater Schlüssel (dieses Backup ist verschlüsselt)"), keyArea,
        h("div", { class: "row", style: "margin-top:8px" }, h("input", { type: "file", accept: ".txt,text/plain", onchange: async (e) => {
          const f = e.target.files[0]; if (!f) return;
          key = await f.text(); keyArea.value = key; upd();
        } }), h("span", { class: "muted" }, "oder Schlüsseldatei laden"))) : null,
      h("div", { class: "field", style: "margin-top:16px" }, h("label", { class: "f" }, "Tippe WIEDERHERSTELLEN zur Bestätigung"),
        h("input", { type: "text", oninput: (e) => { typed = e.target.value; upd(); } })),
      h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"), go));
  });
}

function confirmRestoreDb(name, d) {
  modal((box, close) => {
    let key = "", target = d.source || "";
    const nm = d.container || (d.source || "").split("/").pop();
    const keyArea = h("textarea", { rows: 3, placeholder: "AGE-SECRET-KEY-1…", class: "mono", oninput: (e) => { key = e.target.value; } });
    box.append(h("h2", {}, "Datenbank einspielen"),
      h("div", { class: "notice warn" }, d.kind === "sqlite"
        ? "Die Datei wird ersetzt; die vorhandene bleibt als .pre-restore-… erhalten. Der zugehörige Container sollte gestoppt sein."
        : `Der Dump wird in den laufenden Container „${nm}“ eingespielt. Bestehende Daten gleichen Namens können überschrieben oder ergänzt werden.`),
      d.kind === "sqlite" ? h("div", { class: "field" }, h("label", { class: "f" }, "Zielpfad"),
        h("input", { type: "text", value: target, oninput: (e) => { target = e.target.value; } })) : null,
      d.encrypted ? h("div", { class: "field" }, h("label", { class: "f" }, "🔒 Privater Schlüssel"), keyArea) : null,
      h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: close }, "Abbrechen"),
        h("button", { class: "btn danger solid", onclick: guard(async () => {
          await api("POST", "restore/db/start", { backup: name, file: d.file, confirm: true, key: d.encrypted ? key : undefined, target: d.kind === "sqlite" ? target : undefined });
          key = ""; close(); S.dismissed = null; S.jobOpen = true; S.logNext = 0; S.logLines = []; pollJob();
        }) }, "Jetzt einspielen")));
  });
}

/* ---------------------------------------------------------------- boot */
(async function init() {
  S.route = location.hash.slice(1) || "dashboard";
  window.addEventListener("hashchange", () => { S.route = location.hash.slice(1) || "dashboard"; render(); });
  try { S.status = await get("status"); } catch (e) { toast(e.message, true); }
  await render();
  setInterval(pollJob, 1200);
  pollJob();
})();
