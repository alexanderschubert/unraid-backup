#!/usr/bin/env python3
"""Unraid Backup – Webserver (nur Standardbibliothek)."""
import base64
import hmac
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
        for k in ("destination", "compression", "retention", "stop_containers", "stop_vms", "schedule"):
            if k in saved:
                cfg[k] = saved[k]
        known = {i["id"]: i for i in cfg["items"]}
        merged = []
        for it in saved.get("items", []):
            base = known.pop(it.get("id"), {})
            merged.append({**base, **it})
        merged += list(known.values())
        cfg["items"] = merged
    except (OSError, ValueError):
        pass
    return cfg


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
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
    s = c.get("schedule")
    if isinstance(s, dict) and re.match(r"^\d{2}:\d{2}$", str(s.get("time", ""))):
        cfg["schedule"] = {"enabled": bool(s.get("enabled")), "time": s["time"],
                           "days": [d for d in s.get("days", []) if d in range(7)]}
    if isinstance(c.get("items"), list):
        items = []
        for it in c["items"]:
            if not isinstance(it, dict) or not re.match(r"^[a-z0-9_-]{1,32}$", str(it.get("id", ""))):
                continue
            if not str(it.get("path", "")).startswith("/"):
                continue
            items.append({
                "id": it["id"], "label": str(it.get("label") or it["id"])[:100],
                "path": it["path"].rstrip("/") or "/", "enabled": bool(it.get("enabled")),
                "sparse": bool(it.get("sparse")), "builtin": bool(it.get("builtin")),
                "exclude": [str(x) for x in it.get("exclude", []) if str(x).strip()][:50],
                "hint": str(it.get("hint", ""))[:200],
            })
        if items:
            cfg["items"] = items
    return cfg


# --------------------------------------------------------------------------
# Scheduler
# --------------------------------------------------------------------------
def next_run(cfg, now=None):
    s = cfg["schedule"]
    if not s.get("enabled") or not s.get("days"):
        return None
    now = now or datetime.datetime.now()
    hh, mm = map(int, s["time"].split(":"))
    for add in range(8):
        d = (now + datetime.timedelta(days=add)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d > now and d.weekday() in s["days"]:
            return d
    return None


def scheduler_loop():
    while True:
        time.sleep(20)
        try:
            cfg = load_config()
            s = cfg["schedule"]
            if not s.get("enabled"):
                continue
            now = datetime.datetime.now()
            if now.strftime("%H:%M") != s["time"] or now.weekday() not in s["days"]:
                continue
            key = now.strftime("%Y-%m-%d %H:%M")
            st = load_state()
            if st.get("last_scheduled") == key:
                continue
            st["last_scheduled"] = key
            save_json(STATE_FILE, st)
            ids = [i["id"] for i in cfg["items"] if i.get("enabled")]
            JOBS.start("backup", "Geplantes Backup", lambda job: engine.run_backup(job, cfg, ids))
        except engine.Busy:
            pass
        except Exception as e:  # noqa
            print("scheduler:", e, file=sys.stderr)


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
    elif kind == "smb":
        host, share = str(body.get("host", "")), str(body.get("share", ""))
        if not re.match(r"^[A-Za-z0-9._-]+$", host) or not re.match(r"^[A-Za-z0-9._ $-]+$", share):
            raise ValueError("Ungültiger Host oder Freigabename")
        creds = tempfile.NamedTemporaryFile("w", delete=False)
        os.chmod(creds.name, 0o600)
        creds.write("username=%s\npassword=%s\n" % (body.get("user", "guest"), body.get("password", "")))
        creds.close()
        cmd = ["mount", "-t", "cifs", "//%s/%s" % (host, share), mp, "-o", "credentials=" + creds.name + ",iocharset=utf8"]
    elif kind == "nfs":
        host, export = str(body.get("host", "")), str(body.get("share", ""))
        if not re.match(r"^[A-Za-z0-9._-]+$", host) or not re.match(r"^/[A-Za-z0-9._/-]*$", export):
            raise ValueError("Ungültiger Host oder Export")
        cmd = ["mount", "-t", "nfs", "-o", "nolock", "%s:%s" % (host, export), mp]
        creds = None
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

    def _authed(self):
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                return hmac.compare_digest(pw, PASSWORD)
            except Exception:  # noqa
                return False
        return False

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
        if not self._authed():
            return self._send(401, {"error": "Anmeldung erforderlich"},
                              extra={"WWW-Authenticate": 'Basic realm="Unraid Backup"'})
        u = urlparse(self.path)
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
        cfg = load_config()
        if path == "status" and method == "GET":
            return self._send(200, self._status(cfg))
        if path == "config":
            if method == "GET":
                return self._send(200, cfg)
            if method == "PUT":
                with _cfg_lock:
                    new = sanitize_config(body)
                    save_json(CONFIG_FILE, new)
                return self._send(200, new)
        if path == "items" and method == "GET":
            out = []
            for it in cfg["items"]:
                exists = os.path.isdir(it["path"])
                out.append({**it, "exists": exists,
                            "size": engine.SIZES.get(it["id"], it["path"]) if exists else None})
            return self._send(200, out)
        if path == "backups" and method == "GET":
            return self._send(200, engine.list_backups(cfg))
        if path == "backup" and method == "GET":
            return self._send(200, engine.load_manifest(cfg, q["name"][0]))
        if path == "backup" and method == "DELETE":
            if JOBS.busy():
                raise engine.Busy()
            engine.delete_backup(cfg, q["name"][0])
            return self._send(200, {"ok": True})
        if path == "inventory" and method == "GET":
            return self._send(200, engine.inventory())
        if path == "backup/start" and method == "POST":
            ids = body.get("items") or [i["id"] for i in cfg["items"] if i.get("enabled")]
            job = JOBS.start("backup", "Backup", lambda j: engine.run_backup(j, cfg, ids))
            return self._send(200, job.snapshot())
        if path == "restore/start" and method == "POST":
            if body.get("confirm") is not True:
                raise ValueError("Bestätigung fehlt")
            name, sels = body["backup"], body["items"]
            engine.resolve_backup(cfg, name)
            job = JOBS.start("restore", "Wiederherstellung", lambda j: engine.run_restore(j, cfg, name, sels))
            return self._send(200, job.snapshot())
        if path == "verify/start" and method == "POST":
            name = body["backup"]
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
        last = engine.list_backups(cfg)
        nr = next_run(cfg)
        return {
            "mode": MODE, "hostname": engine.hostname(), "unraid_version": engine.unraid_version(),
            "destination": {"path": cfg["destination"], "exists": os.path.isdir(cfg["destination"]),
                            "writable": os.access(cfg["destination"], os.W_OK),
                            **engine.disk_usage(cfg["destination"])},
            "backups": len(last), "last_backup": last[0] if last else None,
            "next_run": nr.isoformat() if nr else None,
            "schedule_enabled": cfg["schedule"].get("enabled", False),
            "tools": {n: bool(engine.which(n)) for n in ("zstd", "docker", "virsh", "pigz")},
            "gnu_tar": engine.TAR_GNU, "auth": bool(PASSWORD),
        }


def main():
    threading.Thread(target=scheduler_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("Unraid Backup läuft auf Port %d (Modus: %s, Config: %s)" % (PORT, MODE, CONFIG_DIR), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
