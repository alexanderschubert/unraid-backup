#!/usr/bin/env python3
"""Unraid Backup Manager – Webserver (nur Standardbibliothek)."""
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine  # noqa: E402
import auth  # noqa: E402
import gaps  # noqa: E402
import notify  # noqa: E402
import plans  # noqa: E402
import power  # noqa: E402
import runs  # noqa: E402
import targets as T  # noqa: E402
from netmount import HOST_RE, validate_share, share_source, mounted_source, mount_network  # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MODE = engine.env("UB_MODE", "docker")                  # docker | rescue
PASSWORD = engine.env("UB_PASSWORD", "")
PORT = int(engine.env("UB_PORT", "8787"))
_cfg_dir = engine.env("UB_CONFIG_DIR", "/config")
if not (os.path.isdir(_cfg_dir) and os.access(_cfg_dir, os.W_OK)):
    _cfg_dir = os.path.join(os.path.expanduser("~"), ".unraid-backup")
CONFIG_DIR = _cfg_dir
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
STATE_FILE = os.path.join(CONFIG_DIR, "state.json")
HISTORY_FILE = os.path.join(CONFIG_DIR, "history.json")
GAPS_FILE = os.path.join(CONFIG_DIR, "gaps.json")
runs.configure(CONFIG_DIR)
AUTH = auth.Auth(CONFIG_DIR, PASSWORD)
PUBLIC_STATIC = {"/login.js", "/app.css", "/logo.svg", "/favicon.svg", "/favicon.ico", "/apple-touch-icon.png"}

JOBS = engine.JobManager()
_cfg_lock = threading.Lock()


# --------------------------------------------------------------------------
# Konfiguration
# --------------------------------------------------------------------------
def load_config():
    cfg = engine.default_config()
    try:
        with open(CONFIG_FILE) as f:
            saved = json.load(f)
        for k in ("destination", "compression", "retention", "stop_containers", "stop_vms", "schedule", "notify", "encryption", "db_dumps", "monitor", "restore_test", "exclude_dirs", "schedules", "plans", "sources_off"):
            if k in saved:
                cfg[k] = saved[k]
        cfg["notify"].setdefault("on_gaps", True)
        if isinstance(saved.get("share"), dict):
            cfg["share"] = {**cfg["share"], **saved["share"]}
        if isinstance(saved.get("targets"), list):
            cfg["targets"] = saved["targets"]
            cfg["targets_set"] = bool(saved.get("targets_set", True))
        known = {i["id"]: i for i in cfg["items"]}
        merged = []
        for it in saved.get("items", []):
            base = known.pop(it.get("id"), {})
            merged.append({**base, **it})
        merged += list(known.values())
        cfg["items"] = merged
    except (OSError, ValueError):
        pass
    if not cfg.get("targets") and not cfg.get("targets_set"):
        cfg["targets"] = T.from_legacy(cfg)        # bisheriges Einzelziel wird zum ersten Ziel
    return cfg


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # enthält ggf. Share-Passwort
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def sanitize_config(c):
    cfg = load_config()
    if isinstance(c.get("destination"), str) and c["destination"].startswith("/"):
        cfg["destination"] = c["destination"].rstrip("/") or "/"
    if c.get("compression") in ("zstd", "gzip", "none"):
        cfg["compression"] = c["compression"]
    if isinstance(c.get("retention"), int) and 0 <= c["retention"] <= 365:
        cfg["retention"] = c["retention"]
    for k in ("stop_containers", "stop_vms"):
        if isinstance(c.get(k), bool):
            cfg[k] = c[k]
    sh = c.get("share")
    if isinstance(sh, dict):
        old = cfg["share"]
        new = {"enabled": bool(sh.get("enabled")),
               "type": sh.get("type") if sh.get("type") in ("smb", "nfs") else "smb",
               "host": str(sh.get("host", "")).strip(), "share": str(sh.get("share", "")).strip(),
               "subpath": "/".join(p for p in str(sh.get("subpath", "")).split("/") if p and p != "."),
               "user": str(sh.get("user", "")).strip(),
               "password": sh["password"] if sh.get("password") else old.get("password", ""),
               "smb_version": sh.get("smb_version") if sh.get("smb_version") in ("", "1.0", "2.0", "2.1", "3.0", "3.1.1") else ""}
        if ".." in new["subpath"].split("/"):
            raise ValueError("Unterordner darf kein '..' enthalten")
        if new["enabled"]:
            validate_share(new)
        cfg["share"] = new
    enc = c.get("encryption")
    if isinstance(enc, dict):
        rec = str(enc.get("recipient", "")).strip()
        on = bool(enc.get("enabled"))
        if rec and not engine.AGE_RE.match(rec):
            raise ValueError("Ungültiger öffentlicher Schlüssel (muss mit age1… beginnen)")
        if on and not rec:
            raise ValueError("Zum Aktivieren der Verschlüsselung fehlt der öffentliche Schlüssel")
        cfg["encryption"] = {"enabled": on, "recipient": rec}
    ex = c.get("exclude_dirs")
    if isinstance(ex, dict):
        cfg["exclude_dirs"] = {k: sorted({d for d in v if isinstance(d, str) and d and "/" not in d and d not in (".", "..")})[:2000]
                               for k, v in ex.items() if re.match(r"^[a-z0-9_-]{1,32}$", str(k)) and isinstance(v, list) and v}
    tg = c.get("targets")
    if isinstance(tg, list):
        old = {t["id"]: t for t in cfg.get("targets", [])}
        out, used = [], set()
        for t in tg[:20]:
            if not isinstance(t, dict):
                continue
            t = dict(t)
            if not T.ID_RE.match(str(t.get("id", ""))):
                t["id"] = T.new_id(used | set(old), str(t.get("name", "")))
            if t["id"] in used:
                continue
            used.add(t["id"])
            out.append(T.sanitize(t, old.get(t["id"])))
        cfg["targets"], cfg["targets_set"] = out, True
        runs.invalidate()
    plans.sanitize(c, cfg)
    dbd = c.get("db_dumps")
    if isinstance(dbd, dict):
        cfg["db_dumps"] = {"enabled": bool(dbd.get("enabled")), "sqlite": bool(dbd.get("sqlite")),
                           "skip": [n for n in dbd.get("skip", []) if isinstance(n, str) and re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", n)][:50]}
    rt = c.get("restore_test")
    if isinstance(rt, dict) and re.match(r"^\d{2}:\d{2}$", str(rt.get("time", ""))):
        cfg["restore_test"] = {
            "enabled": bool(rt.get("enabled")), "time": rt["time"],
            "days": [d for d in rt.get("days", []) if d in range(7)],
            "sample": rt["sample"] if isinstance(rt.get("sample"), int) and 1 <= rt["sample"] <= 100 else 10,
            "which": rt.get("which") if rt.get("which") in ("latest", "random") else "latest",
            "max_deep_gb": rt["max_deep_gb"] if isinstance(rt.get("max_deep_gb"), int) and 1 <= rt["max_deep_gb"] <= 100000 else 50,
            "read_percent": rt["read_percent"] if isinstance(rt.get("read_percent"), int) and 0 <= rt["read_percent"] <= 100 else 5}
    mo = c.get("monitor")
    if isinstance(mo, dict):
        old = cfg.get("monitor", {})
        url = str(mo.get("url", "")).strip()[:500] or old.get("url", "")
        typ = mo.get("type") if mo.get("type") in notify.MONITOR_TYPES else "healthchecks"
        if mo.get("clear_url"):
            url = ""
        if url and not url.startswith(("http://", "https://")):
            raise ValueError("Ping-URL muss mit http:// oder https:// beginnen")
        if mo.get("enabled") and not url:
            raise ValueError("Zum Aktivieren der Überwachung fehlt die Ping-URL")
        cfg["monitor"] = {"enabled": bool(mo.get("enabled")), "type": typ, "url": url}
    nt = c.get("notify")
    if isinstance(nt, dict):
        old = {t.get("id"): t for t in cfg["notify"].get("targets", [])}
        targets = []
        for t in nt.get("targets", [])[:10]:
            if not isinstance(t, dict) or t.get("type") not in notify.TYPES:
                continue
            tid = re.sub(r"[^a-z0-9_-]", "", str(t.get("id", "")).lower())[:24] or "t%d" % (len(targets) + 1)
            new = {"id": tid, "type": t["type"], "name": str(t.get("name", ""))[:40]}
            for fld in notify.FIELDS[t["type"]]:
                v = str(t.get(fld, "")).strip()[:300]
                if fld in notify.SECRETS and not v:
                    v = old.get(tid, {}).get(fld, "")
                new[fld] = v
            targets.append(new)
        cfg["notify"] = {"on_success": bool(nt.get("on_success")), "on_error": bool(nt.get("on_error")),
                         "on_gaps": bool(nt.get("on_gaps", True)), "targets": targets}
    s = c.get("schedule")
    if isinstance(s, dict) and re.match(r"^\d{2}:\d{2}$", str(s.get("time", ""))):
        cfg["schedule"] = {"enabled": bool(s.get("enabled")), "time": s["time"],
                           "days": [d for d in s.get("days", []) if d in range(7)]}
    if isinstance(c.get("items"), list):
        items = []
        known = {i["id"]: i for i in engine.default_items()}
        for it in c["items"]:
            if not isinstance(it, dict) or not re.match(r"^[a-z0-9_-]{1,32}$", str(it.get("id", ""))):
                continue
            base = known.get(it["id"])
            path = str(it.get("path", "")).strip()
            if base:
                # Eingebaute Quellen: Name, Hinweis und Sparse-Verhalten sind fest; nur Pfad (nie leer), Ausschlüsse und "aktiv" sind änderbar
                if not path.startswith("/") or path.rstrip("/") == "":
                    path = base["path"]
                label, hint, sparse, builtin = base["label"], base["hint"], base["sparse"], True
            else:
                if not path.startswith("/") or path.rstrip("/") == "" or path.startswith(("/proc", "/sys", "/dev")):
                    continue                                     # eigene Ordner brauchen einen sinnvollen absoluten Pfad
                label = str(it.get("label") or "").strip()[:100] or "Eigener Ordner"
                hint, sparse, builtin = str(it.get("hint", ""))[:200], bool(it.get("sparse")), False
            items.append({
                "id": it["id"], "label": label, "path": path.rstrip("/") or "/", "enabled": bool(it.get("enabled")),
                "sparse": sparse, "builtin": builtin,
                "exclude": [str(x).strip() for x in it.get("exclude", []) if str(x).strip()][:50],
                "hint": hint,
            })
        if items:
            cfg["items"] = items
    return cfg


# --------------------------------------------------------------------------
# Benachrichtigungen
# --------------------------------------------------------------------------
def monitor_ping(job, event, message=""):
    """Ping-Überwachung nur für Backups (nicht für Restore/Prüfung)."""
    mon = load_config().get("monitor", {})
    if job.kind != "backup" or not mon.get("enabled") or not mon.get("url"):
        return
    try:
        notify.ping(mon, event, message)
    except Exception as e:  # noqa
        job.say("Ping-Überwachung fehlgeschlagen (%s): %s" % (event, e), "warn")


_hist_lock = threading.Lock()
HISTORY_MAX = 150
HISTORY_LOG_LINES = 400


def load_history():
    try:
        with open(HISTORY_FILE) as f:
            h = json.load(f)
        return h if isinstance(h, list) else []
    except (OSError, ValueError):
        return []


def record_history(job):
    """Hält jeden abgeschlossenen Lauf (Backup, Restore, Prüfung, Restore-Test) mit seinem Protokoll fest."""
    if job.state not in ("done", "error", "cancelled"):
        return
    log = job.log
    if len(log) > HISTORY_LOG_LINES:        # Anfang und Ende behalten
        log = log[:100] + [{"t": log[100]["t"], "level": "info", "msg": "… %d Zeilen ausgelassen …" % (len(log) - HISTORY_LOG_LINES)}] + log[-(HISTORY_LOG_LINES - 101):]
    res = job.result or {}
    entry = {"id": job.id, "kind": job.kind, "title": job.title, "state": job.state, "error": job.error,
             "started": job.started, "finished": job.finished or time.time(),
             "bytes": res.get("bytes"), "warnings": sum(1 for l in job.log if l["level"] == "warn"),
             "summary": {k: res[k] for k in ("name", "archives", "dumps", "files_sampled", "problems") if k in res},
             "log": [{"t": round(l["t"], 1), "level": l["level"], "msg": l["msg"][:500]} for l in log]}
    with _hist_lock:
        h = load_history()
        h.insert(0, entry)
        save_json(HISTORY_FILE, h[:HISTORY_MAX])


def default_selection(cfg, ids):
    """Gespeicherte Abwahl (Container/VMs/Ordner) -> Auswahl der Unterordner je Quelle. Neue Ordner sind automatisch dabei."""
    sel = {}
    for it in cfg["items"]:
        ex = (cfg.get("exclude_dirs") or {}).get(it["id"])
        if it["id"] in ids and ex and os.path.isdir(it["path"]):
            kids = engine.list_children(it["path"])
            keep = [k for k in kids if k not in ex]
            if len(keep) != len(kids):
                sel[it["id"]] = keep
    return sel


def emergency_sheet(cfg):
    """Daten für das druckbare Notfallblatt (Schlüssel, Ziele – ohne Zugangsdaten)."""
    return {"key": runs.read_emergency(), "host": engine.hostname(), "date": datetime.date.today().isoformat(),
            "unraid_version": engine.unraid_version(),
            "targets": [{"name": t["name"], "kind": t["kind"], "where": T.describe(t)} for t in cfg.get("targets", [])]}


def on_job_started(job):
    monitor_ping(job, "start", "Backup gestartet auf %s" % engine.hostname())


def on_job_finished(job):
    try:
        record_history(job)
    except Exception as e:  # noqa
        print("history:", e, file=sys.stderr)
    if job.kind == "restoretest" and job.state in ("done", "error"):
        st = load_state()
        st["restore_test"] = {"at": engine.iso_local(), "ok": job.state == "done",
                              "error": job.error, **(job.result or {})}
        save_json(STATE_FILE, st)
    if job.kind == "backup" and job.state in ("done", "error", "cancelled"):
        if job.state == "done":
            res = job.result or {}
            monitor_ping(job, "success", "Backup OK auf %s%s" % (
                engine.hostname(), (", " + engine.human(res["bytes"])) if res.get("bytes") else ""))
        else:
            monitor_ping(job, "fail", "Backup %s auf %s: %s" % (
                "abgebrochen" if job.state == "cancelled" else "fehlgeschlagen", engine.hostname(), job.error or ""))
    n = load_config().get("notify", {})
    if not n.get("targets") or job.state not in ("done", "error"):
        return
    if (job.state == "done" and not n.get("on_success")) or (job.state == "error" and not n.get("on_error")):
        return
    host = engine.hostname()
    what = {"backup": "Backup", "restore": "Wiederherstellung", "verify": "Prüfung", "restoretest": "Restore-Test"}.get(job.kind, job.title)
    dur = engine.human_dur((job.finished or time.time()) - job.started)
    if job.state == "done":
        title = "✅ %s erfolgreich – %s" % (what, host)
        done = getattr(job, "contents", [])
        lines = runs.contents_text(done)
        size = sum(d.get("bytes") or 0 for d in done) or (job.result or {}).get("bytes")
        if size:
            lines.append("%s: %s" % ("Neu gespeichert" if done else "Größe", engine.human(size)))
        lines.append("Dauer: %s" % dur)
        warns = sum(1 for l in job.log if l["level"] == "warn")
        if warns:
            lines.append("%d Warnung(en) – Details im Log." % warns)
        level = "warn" if warns else "ok"
    else:
        title = "❌ %s fehlgeschlagen – %s" % (what, host)
        lines = ["Fehler: %s" % job.error, "Dauer: %s" % dur]
        part = runs.contents_text(getattr(job, "contents", []))
        if part:
            lines += ["", "Trotzdem gesichert:"] + part
        level = "error"
    notify.send_all(n["targets"], title, "\n".join(lines), level)


JOBS.on_finish = on_job_finished
JOBS.on_start = on_job_started


# --------------------------------------------------------------------------
# Scheduler
# --------------------------------------------------------------------------
def next_run_of(sched, now=None):
    if not sched.get("enabled") or not sched.get("days"):
        return None
    now = now or datetime.datetime.now()
    hh, mm = map(int, sched["time"].split(":"))
    for add in range(8):
        d = (now + datetime.timedelta(days=add)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d > now and d.weekday() in sched["days"]:
            return d
    return None


def next_run(cfg, now=None):
    """Nächster geplanter Lauf über alle Zeitpläne."""
    runs_ = [r for r in (next_run_of(x, now) for x in plans.schedule_list(cfg)) if r]
    return min(runs_) if runs_ else None


def _children_of(it):
    return engine.list_children(it["path"])


def plan_groups(cfg, schedule=None, include_off=False):
    return plans.groups(cfg, engine.containers_catalog(), engine.vms_catalog(), _children_of, schedule=schedule, include_off=include_off)


def run_groups(job, cfg, grps, plan):
    """Führt die Läufe einer Gruppenliste nacheinander aus; ein Fehler stoppt die übrigen nicht."""
    if not grps:
        raise RuntimeError("Keine aktive Quelle für diesen Plan.")
    errs = []
    for i, g in enumerate(grps, 1):
        job.say("Lauf %d von %d (%s, %d Quelle(n))" % (i, len(grps), plan, len(g["keys"])))
        try:
            runs.run_backup(job, cfg, g["ids"], g["selection"], g["targets"], plan)
        except engine.Cancelled:
            raise
        except Exception as e:  # noqa
            errs.append(str(e))
            job.say("FEHLER: %s" % e, "error")
    if errs:
        raise RuntimeError("; ".join(errs[:3]))


_pending = []
_pending_lock = threading.Lock()


def restore_test_due(cfg, now):
    rt = cfg.get("restore_test") or {}
    return bool(rt.get("enabled") and rt.get("days") and now.strftime("%H:%M") == rt.get("time") and now.weekday() in rt["days"])


def gap_report(cfg):
    if MODE == "rescue":
        return []
    ov = plans.overview(cfg, engine.containers_catalog(), engine.vms_catalog(), _children_of)
    errs = {}
    last = runs.last_backups(cfg, errs)
    return gaps.report(GAPS_FILE, cfg, ov, last, errs)


def gap_check(cfg, now=None):
    """Einmal täglich: Lücken melden (nicht während ein Auftrag läuft)."""
    now = now or datetime.datetime.now().astimezone()
    if MODE == "rescue" or JOBS.busy() or _pending or not gaps.check_due(GAPS_FILE, now):
        return False
    n = cfg.get("notify", {})

    def send(text):
        if not n.get("targets") or not n.get("on_gaps", True):
            return False
        return any(err is None for _, err in notify.send_all(n["targets"], "⚠️ Lücken im Backup – %s" % engine.hostname(), text, "warn"))
    return gaps.daily(GAPS_FILE, gap_report(cfg), send, now)


def gap_loop():
    """Eigener Faden: Ein langsames Ziel darf den Zeitplan nicht aufhalten."""
    while True:
        time.sleep(60)
        try:
            gap_check(load_config())
        except Exception as e:  # noqa
            print("gaps:", e, file=sys.stderr)


def scheduler_loop():
    while True:
        time.sleep(20)
        try:
            cfg = load_config()
            now = datetime.datetime.now()
            if restore_test_due(cfg, now):
                key = now.strftime("%Y-%m-%d %H:%M")
                st = load_state()
                if st.get("last_restore_test_run") != key:
                    st["last_restore_test_run"] = key
                    save_json(STATE_FILE, st)
                    ecfg = effective(cfg)
                    try:
                        def scheduled_test(j, c=ecfg):
                            lst = runs.list_runs(c)
                            if lst:
                                runs.run_restore_test(j, c)
                            else:
                                engine.run_restore_test(j, c)
                        JOBS.start("restoretest", "Geplanter Restore-Test", scheduled_test)
                    except engine.Busy:
                        pass
            # fällige Zeitpläne vormerken (je Minute und Zeitplan nur einmal) und nacheinander starten
            now = datetime.datetime.now()
            st = load_state()
            changed = False
            for sc in plans.schedule_list(cfg):
                if not sc["enabled"] or not sc["days"] or now.strftime("%H:%M") != sc["time"] or now.weekday() not in sc["days"]:
                    continue
                key = now.strftime("%Y-%m-%d %H:%M")
                if st.get("last_scheduled_" + sc["id"]) == key:
                    continue
                st["last_scheduled_" + sc["id"]] = key
                changed = True
                with _pending_lock:
                    if sc["id"] not in _pending:
                        _pending.append(sc["id"])
            if changed:
                save_json(STATE_FILE, st)
            with _pending_lock:
                nxt = _pending[0] if _pending and not JOBS.busy() else None
            if nxt:
                sid = nxt
                grps = plan_groups(cfg, schedule=sid)
                ecfg = cfg

                def scheduled(job, c=ecfg, g=grps, p=sid):
                    job.say("Geplanter Lauf (%s)" % p)
                    run_groups(job, c, g, p)
                try:
                    JOBS.start("backup", "Geplantes Backup" + ("" if sid == "standard" else " (%s)" % sid), scheduled)
                    with _pending_lock:
                        _pending.remove(sid)
                except engine.Busy:
                    pass
        except engine.Busy:
            pass
        except Exception as e:  # noqa
            print("scheduler:", e, file=sys.stderr)


# --------------------------------------------------------------------------
# Netzwerk-Freigabe als Backup-Ziel
# --------------------------------------------------------------------------
SHARE_MP = "/mnt/ub/share"
def ensure_share(s):
    """Bindet die konfigurierte Freigabe ein (falls nötig) und liefert den Mountpoint."""
    src = share_source(s)
    cur = mounted_source(SHARE_MP)
    if cur == src:
        return SHARE_MP
    if cur:
        subprocess.run(["umount", SHARE_MP], capture_output=True)
    mount_network(s["type"], s["host"], s["share"], SHARE_MP, s.get("user", ""), s.get("password", ""), s.get("smb_version", ""))
    return SHARE_MP


def effective(cfg, strict=True):
    """cfg mit aufgelöstem Ziel: bei aktivierter Freigabe wird diese eingebunden."""
    s = cfg.get("share", {})
    if not s.get("enabled"):
        return cfg
    try:
        mp = ensure_share(s)
    except Exception as e:  # noqa
        if strict:
            raise RuntimeError("Freigabe %s nicht erreichbar: %s" % (share_source(s), e))
        return dict(cfg, destination=SHARE_MP, share_error=str(e))
    dest = os.path.join(mp, s.get("subpath", "")) if s.get("subpath") else mp
    return dict(cfg, destination=dest)


def public_config(cfg):
    out = json.loads(json.dumps(cfg))
    out["share"]["has_password"] = bool(out["share"].pop("password", ""))
    out["targets"] = [T.public(t) for t in out.get("targets", [])]
    out["emergency_key"] = runs.emergency_exists()
    mon = out.get("monitor", {})
    u = mon.pop("url", "")      # enthält meist ein Geheimnis (UUID/Token) -> nur Host anzeigen
    mon["has_url"] = bool(u)
    mon["host"] = re.sub(r"^https?://([^/?#]+).*$", r"\1", u) if u else ""
    for t in out["notify"]["targets"]:
        for k in notify.SECRETS:
            if k in t:
                t["has_" + k] = bool(t.pop(k))
    return out


def list_smb_shares(host, user, password):
    if not HOST_RE.match(host):
        raise ValueError("Ungültiger Server")
    if not engine.which("smbclient"):
        raise RuntimeError("smbclient ist nicht installiert")
    cmd = ["smbclient", "-g", "-L", "//" + host] + (["-U", "%s%%%s" % (user, password)] if user else ["-N"])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    names = [l.split("|")[1] for l in r.stdout.splitlines() if l.startswith("Disk|")]
    if not names and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "Keine Freigaben gefunden")
    return names


# --------------------------------------------------------------------------
# Geräte / Mounts (nur Rescue-Modus)
# --------------------------------------------------------------------------
def list_block_devices():
    try:
        r = subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,FSTYPE,LABEL,MOUNTPOINT,MODEL,TYPE,TRAN,RM"],
                           capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout).get("blockdevices", [])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def do_mount(body):
    kind = body.get("type", "device")
    name = re.sub(r"[^A-Za-z0-9_-]", "", str(body.get("name", ""))) or "disk"
    mp = os.path.join("/mnt/ub", name)
    os.makedirs(mp, exist_ok=True)
    if kind == "device":
        dev = str(body.get("device", ""))
        if not re.match(r"^/dev/[A-Za-z0-9/_-]+$", dev):
            raise ValueError("Ungültiges Gerät")
        cmd = ["mount"] + (["-o", "ro"] if body.get("readonly") else []) + [dev, mp]
        creds = None
    elif kind in ("smb", "nfs"):
        host, share = str(body.get("host", "")).strip(), str(body.get("share", "")).strip()
        validate_share({"type": kind, "host": host, "share": share})
        mount_network(kind, host, share, mp, str(body.get("user", "")), str(body.get("password", "")))
        return mp
    else:
        raise ValueError("Unbekannter Typ")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    finally:
        if creds:
            os.unlink(creds.name)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "mount fehlgeschlagen")
    return mp


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "UnraidBackup/1.0"

    def log_message(self, fmt, *args):
        pass

    # -- helpers -----------------------------------------------------------
    def _send(self, code, payload, ctype="application/json", extra=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"error": msg})

    def _cookie(self, name):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _authed(self):
        if not AUTH.enabled:
            return True
        if AUTH.check_token(self._cookie("ub_session")):
            return True
        # Basic nur für Skripte (curl o. ä.). Browser senden Sec-Fetch-*; ein dort gemerkter Basic-Login
        # (aus einer älteren Version) würde sonst Anmeldeseite und Abmelden aushebeln.
        if self.headers.get("Sec-Fetch-Mode"):
            return False
        return AUTH.check_basic(self.headers.get("Authorization", ""))

    def _session_header(self, token, life):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
        return {"Set-Cookie": "ub_session=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" % (token, life, secure)}

    def _login(self):
        ip = self.client_address[0]
        wait = AUTH.wait_time(ip)
        if wait:
            return self._send(429, {"error": "Zu viele Versuche. Bitte in %d Sekunden erneut versuchen." % wait, "retry": wait})
        try:
            body = self._body()
        except ValueError:
            return self._err(400, "Ungültige Anfrage")
        if not AUTH.enabled:
            return self._send(200, {"ok": True})
        if AUTH.verify(str(body.get("password", ""))):
            AUTH.succeeded(ip)
            token, life = AUTH.make_token(bool(body.get("remember")))
            return self._send(200, {"ok": True}, extra=self._session_header(token, life))
        AUTH.failed(ip)
        time.sleep(0.6)
        return self._send(401, {"error": "Falsches Passwort."})

    def _logout(self):
        return self._send(200, {"ok": True}, extra=self._session_header("", 0))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1 << 20:
            raise ValueError("Body zu groß")
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # -- routing -----------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        u = urlparse(self.path)
        # ohne Anmeldung erreichbar: Sitzungsstatus, Anmelden, Abmelden, Dateien der Anmeldeseite
        if u.path == "/api/session" and method == "GET":
            return self._send(200, {"auth": AUTH.enabled, "authed": self._authed(), "source": AUTH.source})
        if u.path in ("/api/login", "/api/logout") and method == "POST":
            if self.headers.get("X-Requested-With") != "ub":
                return self._err(403, "CSRF-Schutz")
            return self._login() if u.path == "/api/login" else self._logout()
        if not self._authed():
            if method == "GET" and u.path in PUBLIC_STATIC:
                return self._static(u.path)
            if u.path.startswith("/api/") or method != "GET":
                return self._send(401, {"error": "Anmeldung erforderlich", "login": True})
            return self._static("/login.html")           # jede Seite zeigt ohne Anmeldung die Anmeldeseite
        if not u.path.startswith("/api/"):
            return self._static(u.path)
        # CSRF-Schutz: Schreibende Aufrufe brauchen einen Custom-Header
        if method != "GET" and self.headers.get("X-Requested-With") != "ub":
            return self._err(403, "CSRF-Schutz")
        try:
            body = self._body() if method in ("POST", "PUT") else {}
            self._api(method, u.path[5:], parse_qs(u.query), body)
        except engine.Busy:
            self._err(409, "Es läuft bereits ein Auftrag.")
        except (ValueError, KeyError) as e:
            self._err(400, str(e))
        except Exception as e:  # noqa
            self._err(500, str(e))

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        fp = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
        if not fp.startswith(STATIC + os.sep) or not os.path.isfile(fp):
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        with open(fp, "rb") as f:
            self._send(200, f.read(), ctype)

    # -- API ---------------------------------------------------------------
    def _api(self, method, path, q, body):
        raw = load_config()
        if path == "status" and method == "GET":
            return self._send(200, self._status(effective(raw, strict=False)))
        if path == "config":
            if method == "GET":
                return self._send(200, public_config(raw))
            if method == "PUT":
                with _cfg_lock:
                    new = sanitize_config(body)
                    save_json(CONFIG_FILE, new)
                return self._send(200, public_config(new))
        if path == "crypto/generate" and method == "POST":
            if not engine.which("age-keygen"):
                raise RuntimeError("age-keygen ist nicht installiert")
            r = subprocess.run(["age-keygen"], capture_output=True, text=True, timeout=15)
            pub = re.search(r"public key:\s*(age1[a-z0-9]{58})", r.stdout + r.stderr)
            priv = re.search(r"(AGE-SECRET-KEY-[A-Z0-9]+)", r.stdout)
            if not pub or not priv:
                raise RuntimeError("Schlüsselerzeugung fehlgeschlagen")
            # Der private Schlüssel wird NICHT gespeichert, nur einmal zurückgegeben.
            return self._send(200, {"public": pub.group(1), "private": priv.group(1),
                                    "file": "# Unraid Backup Manager Wiederherstellungsschlüssel – SICHER AUFBEWAHREN!\n"
                                            "# public key: %s\n%s\n" % (pub.group(1), priv.group(1))})
        if path == "notify/test" and method == "POST":
            stored = {t["id"]: t for t in raw["notify"].get("targets", [])}
            targets = []
            for t in body.get("targets", []):
                if not isinstance(t, dict) or t.get("type") not in notify.TYPES:
                    continue
                t = dict(t)
                for k in notify.SECRETS:
                    if not t.get(k):
                        t[k] = stored.get(t.get("id"), {}).get(k, "")
                targets.append(t)
            if not targets:
                raise ValueError("Kein Ziel konfiguriert")
            res = notify.send_all(targets, "🔔 Unraid Backup Manager – Testnachricht",
                                  "Wenn du das liest, funktioniert die Benachrichtigung auf %s." % engine.hostname(), "ok")
            return self._send(200, {"results": [{"name": n, "error": e} for n, e in res]})
        if path == "monitor/test" and method == "POST":
            mon = dict(raw.get("monitor", {}))
            if body.get("type") in notify.MONITOR_TYPES:
                mon["type"] = body["type"]
            if isinstance(body.get("url"), str) and body["url"].strip():
                mon["url"] = body["url"].strip()
            if not mon.get("url"):
                raise ValueError("Keine Ping-URL eingetragen")
            try:
                notify.ping(mon, "log", "Testping von Unraid Backup Manager (%s)" % engine.hostname())
            except Exception as e:  # noqa
                raise ValueError("Ping fehlgeschlagen: %s" % e)
            return self._send(200, {"ok": True})
        if path == "backup/profile" and method == "GET" and q["name"][0].startswith("@"):
            return self._send(200, runs.load_steckbrief(effective(raw, strict=False), q["name"][0]), "text/html; charset=utf-8", {
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        if path == "backup/profile" and method == "GET":
            bdir = engine.resolve_backup(effective(raw), q["name"][0])
            fp = os.path.join(bdir, "steckbrief.html")
            if not os.path.isfile(fp):
                raise ValueError("Für dieses Backup gibt es keinen Steckbrief")
            with open(fp, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        if path == "target/hostkey" and method == "POST":
            port = body.get("port") if isinstance(body.get("port"), int) else 22
            return self._send(200, {"keys": T.scan_host_key(str(body.get("host", "")).strip(), port)})
        if path == "target/test" and method == "POST":
            old = {t["id"]: t for t in raw.get("targets", [])}
            t = dict(body.get("target") or {})
            t["id"] = t.get("id") if T.ID_RE.match(str(t.get("id", ""))) else "test"
            new = T.sanitize(t, old.get(t["id"]))
            import resticeng
            info = {"ok": True, "path": T.describe(new), "repo": "new"}
            try:
                url, env = T.repo_spec(new, CONFIG_DIR, create=True)
            except OSError as e:
                raise ValueError("Ordner nicht beschreibbar: %s" % e)
            except Exception as e:  # noqa
                raise ValueError("Verbindung fehlgeschlagen: %s" % e)
            if new["kind"] in T.LOCAL:
                base = os.path.dirname(url)
                if not os.access(base, os.W_OK):
                    raise ValueError("Der Ordner ist nicht beschreibbar.")
                info.update(engine.disk_usage(base))
            repo = resticeng.Repo(url, runs.passfile_for(new), env=env, cache_dir=os.path.join(CONFIG_DIR, "cache", "test"))
            try:
                if repo.exists():
                    info["repo"] = "exists"
                    info["runs"] = len(resticeng.complete_runs(repo.snapshots()))
                elif new["kind"] not in T.LOCAL:
                    # Schreibrecht prüfen: Repository wirklich anlegen und sofort wieder entfernen geht nicht – daher init
                    repo.init()
                    info["repo"] = "created"
            except resticeng.ResticError as e:
                if e.kind == "password":
                    info["repo"] = "wrong-password"
                else:
                    raise ValueError("Verbindung fehlgeschlagen: %s" % e)
            return self._send(200, info)
        if path == "auth/password" and method == "POST":
            if JOBS.busy():
                raise engine.Busy()
            AUTH.set_password(str(body.get("new", "")), str(body.get("current", "")))
            extra = {}
            if AUTH.enabled:                       # neue Sitzung für dieses Gerät, alle anderen werden ungültig
                tok, life = AUTH.make_token(False)
                extra = self._session_header(tok, life)
            return self._send(200, {"ok": True, "auth": AUTH.enabled}, extra=extra)
        if path == "history" and method == "GET":
            h = load_history()
            if q.get("id"):
                e = next((x for x in h if x["id"] == q["id"][0]), None)
                if not e:
                    raise ValueError("Eintrag nicht gefunden")
                return self._send(200, e)
            return self._send(200, [{k: v for k, v in x.items() if k != "log"} for x in h])
        if path == "crypto/emergency" and method == "GET":
            return self._send(200, {"exists": runs.emergency_exists(), "password": runs.has_passfile()})
        if path == "crypto/emergency" and method == "POST":
            if JOBS.busy():
                raise engine.Busy()
            if body.get("action") == "sheet":
                if body.get("confirm") is not True:
                    raise ValueError("Bestätigung fehlt")
                return self._send(200, emergency_sheet(raw))
            if body.get("action") == "show":
                if body.get("confirm") is not True:
                    raise ValueError("Bestätigung fehlt")
                key = runs.read_emergency()
                if not key:
                    raise ValueError("Es gibt noch keinen Notfallschlüssel.")
                return self._send(200, {"key": key})
            key, errs = runs.create_emergency(effective(raw, strict=False), rotate=bool(body.get("rotate")))
            return self._send(200, {"key": key, "errors": errs})
        if path == "share/test" and method == "POST":
            s = {**raw["share"], **{k: body.get(k, "") for k in ("type", "host", "share", "user", "smb_version")}}
            if body.get("password"):
                s["password"] = body["password"]
            validate_share(s)
            mp = ensure_share(s)
            dest = os.path.join(mp, "/".join(p for p in str(body.get("subpath", "")).split("/") if p and p != "..")) 
            writable = os.access(mp, os.W_OK)
            found = len(engine.list_backups({"destination": dest})) if os.path.isdir(dest) else 0
            return self._send(200, {"ok": True, "writable": writable, "backups": found,
                                    **engine.disk_usage(mp)})
        if path == "share/list" and method == "POST":
            pw = body.get("password") or raw["share"].get("password", "")
            return self._send(200, {"shares": list_smb_shares(str(body.get("host", "")).strip(), str(body.get("user", "")), pw)})
        cfg = effective(raw, strict=False)
        if path == "plans" and method == "GET":
            ov = plans.overview(cfg, engine.containers_catalog(), engine.vms_catalog(), _children_of,
                                size_of=lambda iid, d: engine.SIZES.get(iid + "/" + d, os.path.join(next(i["path"] for i in cfg["items"] if i["id"] == iid), d)))
            ov["schedules"] = [dict(x, next=(engine.iso_local(next_run_of(x).isoformat()) if next_run_of(x) else None)) for x in ov["schedules"]]
            return self._send(200, ov)
        if path == "plans/enabled" and method == "POST":
            keys = [k for k in body.get("keys") or [] if isinstance(k, str)]
            conts, vms_ = engine.containers_catalog(), engine.vms_catalog()
            with _cfg_lock:
                stored = load_config()
                stored.update(plans.set_enabled(stored, keys, body.get("on") is True, conts, vms_, _children_of))
                save_json(CONFIG_FILE, stored)
            gaps.acknowledge(GAPS_FILE, keys, ok=body.get("on") is not True)      # von Hand ausgeschaltet = gewollt
            return self._send(200, public_config(stored))
        if path == "gaps" and method == "GET":
            return self._send(200, gap_report(cfg))
        if path == "gaps/ok" and method == "POST":
            gaps.acknowledge(GAPS_FILE, [k for k in body.get("keys") or [] if isinstance(k, str)][:500])
            return self._send(200, gap_report(cfg))
        if path == "lastbackups" and method == "GET":
            errs = {}
            return self._send(200, dict(runs.last_backups(cfg, errs), errors=errs))
        if path == "sources" and method == "GET":
            return self._send(200, {"containers": engine.containers_catalog(), "vms": engine.vms_catalog()})
        if path == "items" and method == "GET":
            want_children = q.get("children", ["0"])[0] == "1"
            out = []
            for it in cfg["items"]:
                exists = os.path.isdir(it["path"])
                row = {**it, "exists": exists,
                       "size": engine.SIZES.get(it["id"], it["path"]) if exists else None}
                if want_children and exists:
                    row["children"] = [
                        {"name": n, "size": engine.SIZES.get(it["id"] + "/" + n, os.path.join(it["path"], n))}
                        for n in engine.list_children(it["path"])]
                out.append(row)
            return self._send(200, out)
        if path == "backups" and method == "GET":
            errs = {}
            res = runs.list_runs(cfg, errs) + [dict(b, engine="archive") for b in engine.list_backups(cfg)]
            res.sort(key=lambda b: b.get("created") or "", reverse=True)
            return self._send(200, res)
        if path == "backup" and method == "GET":
            n = q["name"][0]
            return self._send(200, runs.load_manifest(cfg, n) if n.startswith("@") else engine.load_manifest(cfg, n))
        if path == "backup/ls" and method == "GET":
            n = q["name"][0]
            if not n.startswith("@"):
                raise ValueError("Dateiansicht gibt es nur für neue Backups")
            return self._send(200, runs.browse(cfg, n, q["item"][0], (q.get("path") or [""])[0]))
        if path == "backup" and method == "DELETE":
            if JOBS.busy():
                raise engine.Busy()
            n = q["name"][0]
            if n.startswith("@"):
                runs.delete_run(cfg, n)
            else:
                engine.delete_backup(cfg, n)
            return self._send(200, {"ok": True})
        if path == "inventory" and method == "GET":
            return self._send(200, engine.inventory())
        if path == "backup/start" and method == "POST":
            all_now = not body.get("items")
            ids = body.get("items") or [i["id"] for i in cfg["items"] if i.get("enabled")]
            if isinstance(body.get("selection"), dict):
                sel = {k: [str(x) for x in v] for k, v in body["selection"].items() if isinstance(v, list)}
                if body.get("remember"):
                    with _cfg_lock:
                        stored = load_config()
                        ex = dict(stored.get("exclude_dirs") or {})
                        for it in stored["items"]:
                            if it["id"] in ids and os.path.isdir(it["path"]):
                                kids = engine.list_children(it["path"])
                                chosen = set(sel.get(it["id"], kids))
                                ex[it["id"]] = [k for k in kids if k not in chosen]
                        stored["exclude_dirs"] = {k: v for k, v in ex.items() if v}
                        save_json(CONFIG_FILE, stored)
                    cfg = dict(cfg, exclude_dirs=stored["exclude_dirs"])
            else:
                sel = default_selection(cfg, ids)

            tids = [x for x in body.get("targets", []) if isinstance(x, str)] or None

            def run(j):
                if all_now:                                  # „Jetzt sichern“ ohne Auswahl: alle aktiven Quellen, je nach eigenem Plan
                    run_groups(j, cfg, plan_groups(cfg, include_off=True), "manual")
                else:
                    runs.run_backup(j, cfg, ids, sel, tids, "manual")
                if j.result and j.result.get("avg_speed"):
                    st = load_state()
                    st["last_speed"] = j.result["avg_speed"]
                    save_json(STATE_FILE, st)
            job = JOBS.start("backup", "Backup", run)
            return self._send(200, job.snapshot())
        if path == "restore/start" and method == "POST":
            if body.get("confirm") is not True:
                raise ValueError("Bestätigung fehlt")
            name, sels = body["backup"], body["items"]
            if name.startswith("@"):
                runs.parse_name(cfg, name)
                job = JOBS.start("restore", "Wiederherstellung", lambda j: runs.run_restore(j, cfg, name, sels))
                return self._send(200, job.snapshot())
            engine.resolve_backup(cfg, name)
            key = body.get("key") if isinstance(body.get("key"), str) else None
            enc_ids = {i["id"] for i in engine.load_manifest(cfg, name)["items"] if i.get("encrypted")}
            if any(x.get("id") in enc_ids for x in sels):
                if not key or "AGE-SECRET-KEY-" not in key:
                    raise ValueError("Dieses Backup ist verschlüsselt – bitte den privaten Schlüssel angeben.")
                if not engine.which("age"):
                    raise ValueError("'age' ist nicht installiert")
            job = JOBS.start("restore", "Wiederherstellung", lambda j: engine.run_restore(j, cfg, name, sels, key))
            return self._send(200, job.snapshot())
        if path == "restore/db/start" and method == "POST":
            if body.get("confirm") is not True:
                raise ValueError("Bestätigung fehlt")
            name, file = body["backup"], str(body["file"])
            if name.startswith("@"):
                runs.parse_name(cfg, name)
                target = body.get("target") if isinstance(body.get("target"), str) and body["target"].startswith("/") else None
                job = JOBS.start("restore", "Datenbank-Wiederherstellung", lambda j: runs.run_restore_db(j, cfg, name, file, target))
                return self._send(200, job.snapshot())
            engine.resolve_backup(cfg, name)
            ent = next((d for d in engine.load_manifest(cfg, name).get("databases", []) if d.get("file") == file and d.get("ok")), None)
            if not ent:
                raise ValueError("Dump nicht gefunden")
            key = body.get("key") if isinstance(body.get("key"), str) else None
            if ent.get("encrypted") and (not key or "AGE-SECRET-KEY-" not in key):
                raise ValueError("Dieser Dump ist verschlüsselt – bitte den privaten Schlüssel angeben.")
            target = body.get("target") if isinstance(body.get("target"), str) and body["target"].startswith("/") else None
            job = JOBS.start("restore", "Datenbank-Wiederherstellung",
                             lambda j: engine.run_restore_db(j, cfg, name, file, key, target))
            return self._send(200, job.snapshot())
        if path == "restoretest/start" and method == "POST":
            name = body.get("backup") or None
            if not name or name.startswith("@"):
                newest = runs.list_runs(cfg)
                legacy = engine.list_backups(cfg)
                if name or (newest and (not legacy or newest[0]["created"] >= (legacy[0].get("created") or ""))):
                    name = name or max(newest, key=lambda b: b["created"])["name"]
                    runs.parse_name(cfg, name)
                    job = JOBS.start("restoretest", "Restore-Test", lambda j: runs.run_restore_test(j, cfg, name))
                    return self._send(200, job.snapshot())
            if name:
                engine.resolve_backup(cfg, name)
            key = body.get("key") if isinstance(body.get("key"), str) else None
            if key and "AGE-SECRET-KEY-" in key and not engine.which("age"):
                raise ValueError("'age' ist nicht installiert")
            job = JOBS.start("restoretest", "Restore-Test", lambda j: engine.run_restore_test(j, cfg, name, key))
            return self._send(200, job.snapshot())
        if path == "verify/start" and method == "POST":
            name = body["backup"]
            if name.startswith("@"):
                runs.parse_name(cfg, name)
                job = JOBS.start("verify", "Prüfung", lambda j: runs.run_verify(j, cfg, name))
                return self._send(200, job.snapshot())
            engine.resolve_backup(cfg, name)
            job = JOBS.start("verify", "Prüfung", lambda j: engine.run_verify(j, cfg, name))
            return self._send(200, job.snapshot())
        if path == "job" and method == "GET":
            j = JOBS.current
            return self._send(200, j.snapshot(int(q.get("since", ["0"])[0])) if j else {"state": "idle"})
        if path == "job/cancel" and method == "POST":
            if JOBS.current:
                JOBS.current.cancel()
            return self._send(200, {"ok": True})
        if path == "fs" and method == "GET":
            p = os.path.normpath(q.get("path", ["/"])[0] or "/")
            try:
                dirs = sorted(d for d in os.listdir(p) if os.path.isdir(os.path.join(p, d)))
            except OSError as e:
                raise ValueError(str(e))
            return self._send(200, {"path": p, "parent": os.path.dirname(p), "dirs": dirs})
        if path == "mkdir" and method == "POST":
            p = os.path.normpath(body["path"])
            if not p.startswith("/"):
                raise ValueError("Pfad muss absolut sein")
            os.makedirs(p, exist_ok=True)
            return self._send(200, {"ok": True})
        if MODE == "rescue":
            if path == "power" and method == "POST":
                action = body.get("action")
                if action not in power.ACTIONS or body.get("confirm") is not True:
                    raise ValueError("Unbekannte Aktion oder Bestätigung fehlt")
                JOBS.close()                                  # läuft noch ein Auftrag: 409, es passiert nichts
                try:
                    power.prepare(T.MOUNT_ROOT)
                    power.execute(action)
                except Exception:
                    JOBS.closed = False
                    raise
                return self._send(200, {"ok": True})
            if path == "disks" and method == "GET":
                return self._send(200, list_block_devices())
            if path == "mount" and method == "POST":
                return self._send(200, {"mountpoint": do_mount(body)})
            if path == "umount" and method == "POST":
                mp = os.path.normpath(body["mountpoint"])
                if not mp.startswith("/mnt/ub/"):
                    raise ValueError("Nur eigene Mounts können gelöst werden")
                r = subprocess.run(["umount", mp], capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError(r.stderr.strip())
                return self._send(200, {"ok": True})
        self._err(404, "Unbekannter Endpunkt")

    def _status(self, cfg):
        errs = {}
        runs_ = runs.list_runs(cfg, errs)
        legacy = [dict(b, engine="archive") for b in engine.list_backups(cfg)]
        last = sorted(runs_ + legacy, key=lambda b: b.get("created") or "", reverse=True)
        nr = next_run(cfg)
        tstat = [target_status(t) for t in cfg.get("targets", []) if t.get("enabled", True)]
        first = tstat[0] if tstat else {"path": "", "exists": False, "writable": False, "share": None,
                                        "error": "Noch kein Backup-Ziel eingerichtet.", "free": 0, "total": 0}
        return {
            "mode": MODE, "hostname": engine.hostname(), "unraid_version": engine.unraid_version(),
            "destination": {k: first.get(k) for k in ("path", "exists", "writable", "share", "error", "free", "total", "used")},
            "targets": tstat, "boot": engine.boot_info(),
            "backups": len(last), "last_backup": last[0] if last else None,
            "next_run": engine.iso_local(nr.isoformat()) if nr else None,
            "now": engine.iso_local(),
            "schedule_enabled": any(x["enabled"] for x in plans.schedule_list(cfg)),
            "tools": {n: bool(engine.which(n)) for n in ("zstd", "docker", "virsh", "pigz", "age", "restic")},
            "encryption": True, "emergency_key": runs.emergency_exists(),
            "gnu_tar": engine.TAR_GNU, "auth": AUTH.enabled, "auth_source": AUTH.source,
            "last_speed": load_state().get("last_speed"),
            "restore_test": load_state().get("restore_test"),
        }


_tstat_cache = {}


def target_status(t):
    """Erreichbarkeit und Speicherplatz eines Ziels (30 s zwischengespeichert, damit Netzwerkziele die Seite nicht bremsen)."""
    now = time.time()
    c = _tstat_cache.get(t["id"])
    if c and now - c[0] < 30:
        return c[1]
    res = {"id": t["id"], "name": t["name"], "kind": t["kind"], "path": T.describe(t),
           "share": T.describe(t) if t["kind"] != "folder" else None, "exists": False, "writable": False, "error": None,
           "free": 0, "total": 0}
    if t["kind"] not in T.LOCAL:
        c2 = _tstat_cache.get(t["id"] + ":remote")
        if c2 and now - c2[0] < 300:
            return c2[1]
        res.update({"exists": True, "writable": True, "share": T.describe(t)})
        try:
            runs.open_repo(t, create=False).exists()
        except Exception as e:  # noqa
            res["error"] = str(e)
        _tstat_cache[t["id"] + ":remote"] = (now, res)
        return res
    try:
        base = T.base_path(t)
        res["exists"] = os.path.isdir(base)
        res["writable"] = os.access(base, os.W_OK) if res["exists"] else False
        if res["exists"]:
            res.update(engine.disk_usage(base))
        elif t["kind"] == "folder":
            res["error"] = "Der Ordner %s existiert nicht." % base
    except Exception as e:  # noqa
        res["error"] = str(e)
    _tstat_cache[t["id"]] = (now, res)
    return res


def main():
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=gap_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("Unraid Backup Manager läuft auf Port %d (Modus: %s, Config: %s)" % (PORT, MODE, CONFIG_DIR), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
