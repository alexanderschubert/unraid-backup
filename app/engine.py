"""Backup-/Restore-Engine für Unraid. Nur Python-Standardbibliothek."""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

CHUNK = 1 << 20
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
APP_DIR = "unraid-backup"


class Cancelled(Exception):
    pass


class Busy(Exception):
    pass


# --------------------------------------------------------------------------
# Umgebung / Pfade
# --------------------------------------------------------------------------
def env(name, default):
    return os.environ.get(name, default)


BOOT = env("UB_BOOT", "/boot")
EMHTTP = env("UB_EMHTTP", "/usr/local/emhttp/plugins")      # nur lesend; liefert die Plugin-Icons
APPDATA = env("UB_APPDATA", "/mnt/user/appdata")
SYSTEM = env("UB_SYSTEM", "/mnt/user/system")
DOMAINS = env("UB_DOMAINS", "/mnt/user/domains")


def boot_info(mounts_text=None):
    """Was ist das Boot-Gerät von Unraid? USB-Stick (vfat) oder interne Boot-Platte (ab Unraid 7.3, ZFS).
    Für das Backup ist nur wichtig, dass BOOT/config vorhanden ist; die Art bestimmt die Anleitung für die Wiederherstellung."""
    best = (None, None, None)
    try:
        text = mounts_text if mounts_text is not None else open("/proc/mounts").read()
        for line in text.splitlines():
            p = line.split()
            if len(p) < 3:
                continue
            mp = p[1].replace("\\040", " ")
            if (BOOT == mp or BOOT.startswith(mp.rstrip("/") + "/")) and (best[0] is None or len(mp) >= len(best[0])):
                best = (mp, p[0], p[2])
    except OSError:
        pass
    _, dev, fstype = best
    if fstype in ("vfat", "msdos", "exfat", "fuseblk"):
        kind = "usb"
    elif fstype == "zfs" or (dev or "").startswith("/dev/nvme"):
        kind = "internal"
    else:
        kind = "unknown"
    cfgdir = os.path.join(BOOT, "config")
    keys = []
    try:
        keys = [f for f in os.listdir(cfgdir) if f.lower().endswith(".key")]
    except OSError:
        pass
    return {"kind": kind, "fstype": fstype, "device": dev, "config": os.path.isdir(cfgdir), "license_key": bool(keys)}


def default_items():
    return [
        {"id": "flash", "label": "Unraid-Boot (Konfiguration, Lizenz, Plugins, Docker-Templates)",
         "path": BOOT, "enabled": True, "sparse": False, "builtin": True,
         "exclude": ["./bz*", "./previous", "./logs", "./System Volume Information"],
         "hint": "Das Wichtigste. Klein und schnell. Enthält /config mit allem, was Unraid ausmacht."},
        {"id": "appdata", "label": "Appdata (Docker-Container-Daten)",
         "path": APPDATA, "enabled": True, "sparse": False, "builtin": True, "exclude": [],
         "hint": "Einstellungen und Datenbanken aller Container."},
        {"id": "libvirt", "label": "VM-Definitionen (libvirt.img)",
         "path": os.path.join(SYSTEM, "libvirt"), "enabled": True, "sparse": True, "builtin": True,
         "exclude": [], "hint": "Enthält alle VM-XMLs und NVRAM. Klein."},
        {"id": "dockerimg", "label": "Docker-Image (docker.img)",
         "path": os.path.join(SYSTEM, "docker"), "enabled": False, "sparse": True, "builtin": True,
         "exclude": [], "hint": "Meist unnötig: Container lassen sich aus den Templates neu erzeugen."},
        {"id": "domains", "label": "VM-Festplatten (domains)",
         "path": DOMAINS, "enabled": False, "sparse": True, "builtin": True, "exclude": [],
         "hint": "Kann sehr groß sein. VMs sollten dafür heruntergefahren sein."},
    ]


def default_config():
    return {
        # Backup-Ziele (restic-Repositories); das alte Einzelziel unten wird beim ersten Start zum Ziel "Standard"
        "targets": [], "targets_set": False,
        # Abgewählte Unterordner je Quelle (z. B. {"appdata": ["jellyfin-cache"]}); neue Ordner/Container sind automatisch dabei
        "exclude_dirs": {},
        # Zeitpläne und Ziele je Quelle/Container/VM (siehe plans.py)
        "schedules": [], "plans": {}, "sources_off": [],
        "destination": env("UB_DEST", "/backups"),
        # Netzwerk-Freigabe als Ziel (ersetzt "destination", wenn enabled)
        "share": {"enabled": False, "type": "smb", "host": "", "share": "", "subpath": "unraid-backups",
                  "user": "", "password": "", "smb_version": ""},
        "compression": "zstd",       # zstd | gzip | none
        "retention": 7,
        "stop_containers": True,
        "stop_vms": False,
        # Datenbank-Dumps (Postgres/MariaDB-Container, optional SQLite-Dateien in Appdata)
        "db_dumps": {"enabled": True, "sqlite": False, "skip": []},
        # Automatischer Restore-Test (Zeitplan): liest das neueste Backup und entpackt Stichproben
        "restore_test": {"enabled": False, "time": "05:00", "days": [6], "sample": 10, "which": "latest", "max_deep_gb": 50, "read_percent": 5},
        # Ping-Überwachung: Healthchecks.io / Uptime Kuma melden, wenn ein geplantes Backup ausbleibt
        "monitor": {"enabled": False, "type": "healthchecks", "url": ""},
        "notify": {"on_success": True, "on_error": True, "on_gaps": True, "targets": []},
        # Verschlüsselung mit age: nur der öffentliche Schlüssel liegt auf dem Server
        "encryption": {"enabled": False, "recipient": ""},
        "items": default_items(),
        "schedule": {"enabled": False, "time": "03:00", "days": [0, 1, 2, 3, 4, 5, 6]},
    }


def which(name):
    return shutil.which(name)


def tar_is_gnu():
    try:
        out = subprocess.run(["tar", "--version"], capture_output=True, text=True).stdout
        return "GNU" in out
    except OSError:
        return False


TAR_GNU = tar_is_gnu()


def compressor(kind):
    """-> (cmd_compress | None, extension)"""
    if kind == "zstd" and which("zstd"):
        return ["zstd", "-T0", "-3", "-q"], ".tar.zst"
    if kind in ("zstd", "gzip"):
        if which("pigz"):
            return ["pigz", "-c"], ".tar.gz"
        return ["gzip", "-c"], ".tar.gz"
    return None, ".tar"


AGE_RE = re.compile(r"^age1[a-z0-9]{58}$")


def decompressor(filename):
    if filename.endswith(".age"):
        filename = filename[:-4]
    if filename.endswith(".zst"):
        return ["zstd", "-dc"]
    if filename.endswith(".gz"):
        return ["pigz", "-dc"] if which("pigz") else ["gzip", "-dc"]
    return None


def hostname():
    try:
        with open(os.path.join(BOOT, "config", "ident.cfg")) as f:
            m = re.search(r'^NAME="?([^"\n]+)"?', f.read(), re.M)
            if m:
                return m.group(1)
    except OSError:
        pass
    import socket
    return socket.gethostname()


def iso_local(s=None):
    """Zeitangabe als ISO-Text mit Zeitzone des Servers (ohne Angabe: jetzt).
    Der Abstand zu UTC steht dabei, damit der Browser auch bei abweichender Zeitzone richtig rechnet.
    Alte Angaben ohne Zeitzone gelten als Ortszeit des Servers."""
    if s is None:
        d = datetime.datetime.now()
    else:
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?$", str(s))
        if not m:
            return s or ""
        d = datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or "").replace("Z", "+00:00"))
    return d.astimezone().isoformat(timespec="seconds")


def unraid_version():
    try:
        with open(os.path.join(BOOT, "changes.txt")) as f:
            m = re.search(r"Version\s+([\w.\-]+)", f.readline())
            return m.group(1) if m else None
    except OSError:
        return None


def disk_usage(path):
    p = path
    while p and not os.path.exists(p):
        p = os.path.dirname(p)
    try:
        u = shutil.disk_usage(p or "/")
        return {"total": u.total, "free": u.free}
    except OSError:
        return {"total": 0, "free": 0}


def human_dur(sec):
    sec = int(max(sec, 0))
    if sec < 60:
        return "%d Sek." % sec
    if sec < 3600:
        return "%d Min. %d Sek." % (sec // 60, sec % 60)
    return "%d Std. %d Min." % (sec // 3600, sec % 3600 // 60)


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.0f %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------
class Job:
    def __init__(self, kind, title):
        self.id = uuid.uuid4().hex[:8]
        self.kind, self.title = kind, title
        self.state = "running"
        self.progress = 0.0
        self.step = ""
        self.error = None
        self.log = []
        self.started = time.time()
        self.finished = None
        self.result = None
        self.bytes_done = 0
        self.bytes_total = 0
        self.speed = 0.0          # Bytes/s (geglättet)
        self.eta = None           # Sekunden
        self._t_last = None
        self._b_last = 0
        self._cancel = threading.Event()
        self._procs = []
        self._lock = threading.Lock()

    def say(self, msg, level="info"):
        with self._lock:
            self.log.append({"t": time.time(), "level": level, "msg": msg})
            if len(self.log) > 5000:
                del self.log[:1000]

    def check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def report(self, done, total):
        """Gesamtfortschritt in Bytes; berechnet Geschwindigkeit und Restzeit."""
        now = time.time()
        self.bytes_done, self.bytes_total = done, total
        if total:
            self.progress = min(done / total * 100, 99.5)
        if self._t_last is None:
            self._t_last, self._b_last = now, done
            return
        dt = now - self._t_last
        if dt >= 1.0:
            inst = max(done - self._b_last, 0) / dt
            self.speed = inst if not self.speed else self.speed * 0.7 + inst * 0.3
            self._t_last, self._b_last = now, done
        if self.speed > 1024 and total > done:
            self.eta = (total - done) / self.speed

    def track(self, proc):
        self._procs.append(proc)
        return proc

    def cancel(self):
        self._cancel.set()
        for p in list(self._procs):
            try:
                p.terminate()
            except OSError:
                pass

    def snapshot(self, since=0):
        with self._lock:
            return {
                "id": self.id, "kind": self.kind, "title": self.title, "state": self.state,
                "progress": round(self.progress, 1), "step": self.step, "error": self.error,
                "bytes_done": self.bytes_done, "bytes_total": self.bytes_total,
                "speed": self.speed, "eta": self.eta,
                "started": self.started, "finished": self.finished, "result": self.result,
                "log": self.log[since:], "next": len(self.log),
            }


class JobManager:
    def __init__(self):
        self.current = None
        self.closed = False           # True = System fährt gerade herunter, keine neuen Aufträge
        self.on_finish = None          # Callback(job), wird nach Abschluss in eigenem Thread aufgerufen
        self.on_start = None           # Callback(job), wird beim Start in eigenem Thread aufgerufen
        self._lock = threading.Lock()

    @staticmethod
    def _safe(cb, job):
        try:
            cb(job)
        except Exception:  # noqa
            pass

    def busy(self):
        return self.current is not None and self.current.state == "running"

    def close(self):
        """Sperrt neue Aufträge vor dem Herunterfahren. Läuft gerade einer: Busy."""
        with self._lock:
            if self.busy() or self.closed:
                raise Busy()
            self.closed = True

    def start(self, kind, title, fn):
        with self._lock:
            if self.busy() or self.closed:
                raise Busy()
            job = Job(kind, title)
            self.current = job

        def runner():
            if self.on_start:
                threading.Thread(target=self._safe, args=(self.on_start, job), daemon=True).start()
            try:
                fn(job)
                if job.state == "running":
                    job.state = "done"
                    job.progress = 100
                    job.eta = 0
                    if job.bytes_total:
                        job.bytes_done = job.bytes_total
            except Cancelled:
                job.state = "cancelled"
                job.say("Abgebrochen.", "warn")
            except Exception as e:  # noqa
                job.state = "error"
                job.error = str(e)
                job.say("FEHLER: %s" % e, "error")
            finally:
                job.finished = time.time()
                for p in job._procs:
                    try:
                        p.kill()
                    except OSError:
                        pass
                if self.on_finish:
                    self._safe(self.on_finish, job)

        threading.Thread(target=runner, daemon=True).start()
        return job


# --------------------------------------------------------------------------
# Größen-Cache (du kann auf großen Appdata-Shares dauern)
# --------------------------------------------------------------------------
class SizeCache:
    """Ermittelt Verzeichnisgrößen im Hintergrund (2 Worker, Ergebnis 15 Min. gültig)."""

    def __init__(self):
        import queue
        self.sizes = {}
        self._q = queue.Queue()
        self._queued = set()
        for _ in range(2):
            threading.Thread(target=self._worker, daemon=True).start()

    def get(self, key, path):
        e = self.sizes.get(key)
        fresh = e and e[0] == path and time.time() - e[2] < 900
        if not fresh and key not in self._queued:
            self._queued.add(key)
            self._q.put((key, path))
        return e[1] if e and e[0] == path else None

    def measure(self, key, path):
        e = self.sizes.get(key)
        if e and e[0] == path and time.time() - e[2] < 900:
            return e[1]
        self._scan(key, path)
        return self.sizes[key][1] if key in self.sizes else 0

    def _worker(self):
        while True:
            key, path = self._q.get()
            try:
                self._scan(key, path)
            finally:
                self._queued.discard(key)

    def _scan(self, key, path):
        total = 0
        try:
            for root, dirs, files in os.walk(path, followlinks=False):
                for f in files:
                    try:
                        st = os.lstat(os.path.join(root, f))
                        total += st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
                    except OSError:
                        pass
        except OSError:
            pass
        self.sizes[key] = (path, total, time.time())


def list_children(path, limit=500):
    try:
        names = sorted(n for n in os.listdir(path) if os.path.isdir(os.path.join(path, n)) and not os.path.islink(os.path.join(path, n)))
    except OSError:
        return []
    return names[:limit]


SIZES = SizeCache()


# --------------------------------------------------------------------------
# Inventar (was lief auf dem Server?)
# --------------------------------------------------------------------------
def _run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def _plugin_icon(cfg, name):
    """Icon eines Plugins: http(s)-URL aus dem <PLUGIN icon="…">-Attribut, sonst ein kleines PNG im Plugin-Ordner (als data:-URI)."""
    pdir = os.path.join(cfg, "plugins")
    try:
        with open(os.path.join(pdir, name + ".plg"), encoding="utf-8", errors="replace") as f:
            head = f.read(4096)
        m = re.search(r"<PLUGIN\b[^>]*?\sicon=[\"']([^\"']+)[\"']", head, re.S | re.I)
        if m and m.group(1).startswith(("http://", "https://")):
            return m.group(1)
    except OSError:
        pass
    cands = [os.path.join(EMHTTP, name, "images", name + ".png"), os.path.join(EMHTTP, name, name + ".png"),
             os.path.join(EMHTTP, name, "images", name + ".svg")]
    cands += [os.path.join(pdir, rel) for rel in (name + "/" + name + ".png", name + "/images/" + name + ".png", name + ".png")]
    for fp in cands:
        try:
            if os.path.isfile(fp) and os.path.getsize(fp) < 80000:
                import base64
                with open(fp, "rb") as f:
                    return ("data:image/svg+xml;base64," if fp.endswith(".svg") else "data:image/png;base64,") + base64.b64encode(f.read()).decode()
        except OSError:
            pass
    return ""


def inventory():
    inv = {"containers": [], "vms": [], "plugins": [], "templates": [], "shares": []}
    cfg = os.path.join(BOOT, "config")

    def names(d, ext):
        try:
            return sorted(f[:-len(ext)] for f in os.listdir(d) if f.endswith(ext))
        except OSError:
            return []

    inv["plugins"] = names(os.path.join(cfg, "plugins"), ".plg")
    inv["plugin_icons"] = {n: ic for n in inv["plugins"] if (ic := _plugin_icon(cfg, n))}
    inv["templates"] = names(os.path.join(cfg, "plugins", "dockerMan", "templates-user"), ".xml")
    inv["shares"] = names(os.path.join(cfg, "shares"), ".cfg")
    if which("docker"):
        rc, out = _run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.State}}"])
        if rc == 0:
            for line in out.splitlines():
                p = line.split("\t")
                if len(p) == 3:
                    inv["containers"].append({"name": p[0], "image": p[1], "state": p[2]})
    if which("virsh"):
        rc, out = _run(["virsh", "-q", "list", "--all", "--name"])
        if rc == 0:
            for name in [n.strip() for n in out.splitlines() if n.strip()]:
                inv["vms"].append({"name": name, "state": _run(["virsh", "-q", "domstate", name])[1].strip()})
    return inv


# --------------------------------------------------------------------------
# Katalog: welche Container/VMs gehören zu welchen Ordnern?
# --------------------------------------------------------------------------
def _share_dir(src, base):
    """Quellpfad -> erster Unterordner unterhalb von <share> (appdata/domains), egal ob /mnt/user, /mnt/cache oder /mnt/diskN."""
    m = re.match(r"^/mnt/[^/]+/%s/([^/]+)" % re.escape(os.path.basename(base.rstrip("/"))), src or "")
    return m.group(1) if m else None


def containers_catalog(appdata=None):
    """Alle Docker-Container mit den Ordnern in appdata, die sie benutzen. -> [{name,image,state,dirs,other}]"""
    appdata = appdata or APPDATA
    if not which("docker"):
        return []
    rc, out = _run(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=30)
    names = [n for n in out.split() if n]
    if rc != 0 or not names:
        return []
    rc, out = _run(["docker", "inspect"] + names, timeout=90)
    try:
        data = json.loads(out)
    except ValueError:
        return []
    mine = _self_container_ids()
    res = []
    for c in data:
        cid = c.get("Id", "")
        if any(cid.startswith(m) or m.startswith(cid[:12]) for m in mine):
            continue
        dirs, other = set(), []
        for m in c.get("Mounts") or []:
            if m.get("Type") != "bind":
                continue
            src = m.get("Source", "")
            d = _share_dir(src, appdata)
            if d:
                dirs.add(d)
            elif src.startswith("/mnt/"):
                other.append(src)
        icon = ((c.get("Config") or {}).get("Labels") or {}).get("net.unraid.docker.icon", "")
        if not str(icon).startswith(("http://", "https://")):
            icon = ""
        res.append({"name": (c.get("Name") or "").lstrip("/"), "image": (c.get("Config") or {}).get("Image", ""), "icon": icon,
                    "state": (c.get("State") or {}).get("Status", ""), "dirs": sorted(dirs), "other": sorted(set(other))})
    return sorted(res, key=lambda x: x["name"].lower())


def vms_catalog(domains=None):
    """Alle VMs mit den Ordnern in domains, in denen ihre Festplatten liegen. -> [{name,state,dirs,other}]"""
    domains = domains or DOMAINS
    if not which("virsh"):
        return []
    rc, out = _run(["virsh", "-q", "list", "--all", "--name"], timeout=30)
    res = []
    if rc != 0:
        return res
    for name in [n.strip() for n in out.splitlines() if n.strip()]:        # VM-Namen dürfen Leerzeichen enthalten
        state = _run(["virsh", "-q", "domstate", name], timeout=15)[1].strip()
        rc2, o2 = _run(["virsh", "-q", "domblklist", name, "--details"], timeout=30)
        dirs, other = set(), []
        for l in o2.splitlines():
            f = l.split(None, 3)
            if len(f) == 4 and f[0] == "file" and f[1] == "disk":
                d = _share_dir(f[3].strip(), domains)
                if d:
                    dirs.add(d)
                else:
                    other.append(f[3].strip())
        res.append({"name": name, "state": state, "dirs": sorted(dirs), "other": sorted(set(other))})
    return sorted(res, key=lambda x: x["name"].lower())


# --------------------------------------------------------------------------
# Container/VM-Steuerung während des Backups
# --------------------------------------------------------------------------
def _self_container_ids():
    # Im Docker-Container entspricht der Hostname der (gekürzten) Container-ID.
    import socket
    return {socket.gethostname()}


def stop_containers(job, stopped=None, only=None):
    """Stoppt laufende Container und gibt sie zurück. `only`: nur diese Namen (None = alle).
    Jeder Container wird VOR dem Stoppen in `stopped` eingetragen, damit er auch nach Abbruch oder Fehler
    wieder gestartet wird. Datenbanken werden zuletzt gestoppt (und damit zuerst wieder gestartet)."""
    stopped = [] if stopped is None else stopped
    if not which("docker"):
        job.say("docker nicht verfügbar – Container werden nicht gestoppt.", "warn")
        return stopped
    import dbdump
    rc, out = _run(["docker", "ps", "--format", "{{.ID}}\t{{.Names}}\t{{.Image}}"])
    mine = _self_container_ids()
    targets = []
    for line in out.splitlines():
        cid, name, image = (line.split("\t") + ["", ""])[:3]
        if not cid or any(cid.startswith(m) or m.startswith(cid) for m in mine):
            continue
        if only is not None and name not in only:
            continue
        targets.append((bool(dbdump.kind_of(image)), cid, name))
    for _, cid, name in sorted(targets, key=lambda t: t[0]):
        job.check()
        job.say("Stoppe Container %s …" % name)
        stopped.append((cid, name))
        _run(["docker", "stop", "-t", "60", cid], timeout=120)
    return stopped


def start_containers(job, targets):
    for cid, name in reversed(targets):
        job.say("Starte Container %s …" % name)
        rc, out = _run(["docker", "start", cid], timeout=60)
        if rc != 0:
            job.say("Container %s ließ sich nicht starten – bitte von Hand starten." % name, "error")


def stop_vms(job, stopped=None, only=None):
    """Wie stop_containers, für laufende VMs."""
    stopped = [] if stopped is None else stopped
    if not which("virsh"):
        return stopped
    rc, out = _run(["virsh", "-q", "list", "--name"])
    vms = [v.strip() for v in out.split("\n") if v.strip() and (only is None or v.strip() in only)]
    for v in vms:
        job.check()
        job.say("Fahre VM %s herunter …" % v)
        stopped.append(v)
        _run(["virsh", "shutdown", v])
    deadline = time.time() + 180
    while vms and time.time() < deadline:
        job.check()
        rc, out = _run(["virsh", "-q", "list", "--name"])
        if not [v for v in out.split("\n") if v.strip() in vms]:
            break
        time.sleep(3)
    return stopped


def start_vms(job, vms):
    for v in vms:
        job.say("Starte VM %s …" % v)
        _run(["virsh", "start", v])


def affected_by(catalog, members):
    """Namen der Container/VMs, deren Ordner gesichert werden. members=None: alle mit Daten dort."""
    return {c["name"] for c in catalog if c["dirs"] and (members is None or set(c["dirs"]) & set(members))}


# --------------------------------------------------------------------------
# Archiv schreiben / lesen
# --------------------------------------------------------------------------
def _errors(errf, job, limit=15):
    errf.seek(0)
    lines = errf.read().decode("utf-8", "replace").splitlines()
    for line in lines[:limit]:
        job.say(line, "warn")
    if len(lines) > limit:
        job.say("… %d weitere Meldungen" % (len(lines) - limit), "warn")
    return lines


def create_archive(job, src, out, excludes, sparse, comp_cmd, total_bytes, on_progress, members=None, recipient=None):
    tar_cmd = ["tar", "-C", src, "--numeric-owner", "-cf", "-"]
    if TAR_GNU:
        tar_cmd.insert(1, "--warning=no-file-changed")
        if sparse:
            tar_cmd.append("--sparse")
    tar_cmd += ["--exclude=%s" % e for e in excludes] + (["./" + m for m in members] if members else ["."])
    errf = tempfile.TemporaryFile()
    tar = job.track(subprocess.Popen(tar_cmd, stdout=subprocess.PIPE, stderr=errf))
    raw = [0]

    # Stufen nach tar: [Kompression] -> [age]. Python füttert die erste Stufe (zählt dabei die Rohbytes).
    stages = []
    if comp_cmd:
        stages.append(job.track(subprocess.Popen(comp_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf)))
    if recipient:
        prev_out = stages[-1].stdout if stages else None
        enc = job.track(subprocess.Popen(["age", "-r", recipient], stdin=prev_out if prev_out else subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=errf))
        if prev_out:
            prev_out.close()
        stages.append(enc)
    feeder = None
    if stages:
        first = stages[0]

        def feed():
            try:
                for chunk in iter(lambda: tar.stdout.read(CHUNK), b""):
                    raw[0] += len(chunk)
                    first.stdin.write(chunk)
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    first.stdin.close()
                except OSError:
                    pass

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        reader = stages[-1].stdout
    else:
        reader = tar.stdout

    h = hashlib.sha256()
    size = 0
    last = 0
    try:
        with open(out, "wb") as f:
            for chunk in iter(lambda: reader.read(CHUNK), b""):
                job.check()
                f.write(chunk)
                h.update(chunk)
                size += len(chunk)
                if not stages:
                    raw[0] = size
                if time.time() - last > 0.5:
                    last = time.time()
                    on_progress(raw[0], total_bytes)
    finally:
        if feeder:
            feeder.join(timeout=5)
    tar.wait()
    for st in stages:
        st.wait()
    lines = _errors(errf, job)
    bad = [st.returncode for st in stages if st.returncode != 0]
    if tar.returncode not in (0, 1) or bad:
        raise RuntimeError("Archivierung fehlgeschlagen (tar=%s%s): %s" % (
            tar.returncode, ", stufen=%s" % bad if bad else "", lines[0] if lines else "unbekannter Fehler"))
    return {"bytes_stored": size, "bytes_raw": raw[0], "sha256": h.hexdigest()}


def extract_archive(job, archive, target, members, flash_mode, on_progress, expected_sha=None, keyfile=None):
    dec_cmd = decompressor(archive)
    encrypted = archive.endswith(".age")
    if encrypted and not keyfile:
        raise RuntimeError("Das Archiv ist verschlüsselt – Schlüssel fehlt.")
    tar_cmd = ["tar", "-xf", "-", "-C", target]
    if flash_mode:      # FAT32-Stick: keine Besitzer/Rechte
        tar_cmd += ["--no-same-owner", "--no-same-permissions"]
    else:
        tar_cmd += ["-p", "--numeric-owner"]
    if members:
        tar_cmd += ["--"] + members
    errf = tempfile.TemporaryFile()
    # Kette: Datei -> [age -d] -> [Dekompression] -> tar
    procs = []
    if encrypted:
        procs.append(["age", "-d", "-i", keyfile])
    if dec_cmd:
        procs.append(dec_cmd)
    started = []
    prev_out = None
    sink = None
    for cmd in procs:
        pr = job.track(subprocess.Popen(cmd, stdin=prev_out if prev_out else subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=errf))
        if prev_out:
            prev_out.close()
        if sink is None:
            sink = pr.stdin
        prev_out = pr.stdout
        started.append(pr)
    tar = job.track(subprocess.Popen(tar_cmd, stdin=prev_out if prev_out else subprocess.PIPE, stderr=errf))
    if prev_out:
        prev_out.close()
    else:
        sink = tar.stdin
    total = os.path.getsize(archive)
    done = 0
    h = hashlib.sha256()
    last = 0
    try:
        with open(archive, "rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                job.check()
                h.update(chunk)
                done += len(chunk)
                sink.write(chunk)
                if time.time() - last > 0.5:
                    last = time.time()
                    on_progress(done, total)
    except BrokenPipeError:
        pass
    finally:
        try:
            sink.close()
        except OSError:
            pass
    tar.wait()
    for pr in started:
        pr.wait()
    lines = _errors(errf, job)
    if tar.returncode not in (0, 1) or any(pr.returncode != 0 for pr in started):
        hint = " (falscher Schlüssel?)" if encrypted else ""
        raise RuntimeError("Entpacken fehlgeschlagen%s: %s" % (hint, lines[0] if lines else "unbekannter Fehler"))
    if expected_sha and h.hexdigest() != expected_sha:
        raise RuntimeError("Prüfsumme stimmt nicht – das Archiv ist beschädigt!")
    return True


def check_key(keyfile, archive):
    """Prüft schnell, ob der Schlüssel das Archiv entschlüsseln kann (liest nur den Anfang)."""
    try:
        with open(archive, "rb") as f:
            head = f.read(1 << 18)      # Header + mehrere 64-KiB-Blöcke, damit age mindestens einen Block entschlüsseln kann
        r = subprocess.run(["age", "-d", "-i", keyfile], input=head, capture_output=True, timeout=30)
        # Bei abgeschnittenem Input meldet age ggf. einen Fehler nach dem ersten Block; ohne Ausgabe = falscher Schlüssel.
        return len(r.stdout) > 0 or r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# --------------------------------------------------------------------------
# Backups auflisten
# --------------------------------------------------------------------------
def backup_root(cfg):
    return os.path.join(cfg["destination"], APP_DIR)


def list_backups(cfg):
    root = backup_root(cfg)
    out = []
    if not os.path.isdir(root):
        return out
    for host in sorted(os.listdir(root)):
        hp = os.path.join(root, host)
        if not os.path.isdir(hp):
            continue
        for ts in os.listdir(hp):
            mp = os.path.join(hp, ts, "manifest.json")
            if not TS_RE.match(ts) or not os.path.isfile(mp):
                continue
            try:
                with open(mp) as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            out.append({
                "name": "%s/%s" % (host, ts), "host": host, "ts": ts,
                "created": iso_local(m.get("created") or ""), "unraid_version": m.get("unraid_version"),
                "items": [{"id": i["id"], "bytes_stored": i.get("bytes_stored", 0)} for i in m.get("items", [])],
                "encrypted": any(i.get("encrypted") for i in m.get("items", [])),
                "databases": [{"kind": d.get("kind"), "name": d.get("container") or os.path.basename(d.get("source", "")),
                               "ok": bool(d.get("ok")), "file": d.get("file"), "error": d.get("error"),
                               "bytes": d.get("bytes_stored", 0), "encrypted": bool(d.get("encrypted"))}
                              for d in m.get("databases", [])],
                "size": sum(i.get("bytes_stored", 0) for i in m.get("items", [])),
            })
    out.sort(key=lambda b: b["ts"], reverse=True)
    return out


def resolve_backup(cfg, name):
    """name = 'host/YYYY-MM-DD_HHMMSS' -> absolute Pfad, validiert."""
    host, _, ts = name.partition("/")
    if not host or "/" in ts or host in (".", "..") or not TS_RE.match(ts) or "\\" in host:
        raise ValueError("Ungültiger Backup-Name")
    p = os.path.join(backup_root(cfg), host, ts)
    if not os.path.isfile(os.path.join(p, "manifest.json")):
        raise ValueError("Backup nicht gefunden")
    return p


def load_manifest(cfg, name):
    with open(os.path.join(resolve_backup(cfg, name), "manifest.json")) as f:
        return json.load(f)


def delete_backup(cfg, name):
    shutil.rmtree(resolve_backup(cfg, name))


def apply_retention(job, cfg):
    keep = int(cfg.get("retention") or 0)
    if keep <= 0:
        return
    mine = [b for b in list_backups(cfg) if b["host"] == hostname()]
    for b in mine[keep:]:
        job.say("Rotation: lösche altes Backup %s" % b["ts"])
        delete_backup(cfg, b["name"])


# --------------------------------------------------------------------------
# Backup
# --------------------------------------------------------------------------
RESTORE_TXT = """UNRAID BACKUP MANAGER – WIEDERHERSTELLUNG
==================================
Erstellt: {created}   Server: {host}   Unraid: {version}

Ohne dieses Programm geht es auch (alle Archive sind normale tar-Dateien):

  Unraid-Stick:   frischen Stick mit Unraid erstellen, dann
                  tar --zstd -xf flash.tar.zst -C /pfad/zum/stick ./config
  Appdata:        tar --zstd -xpf appdata.tar.zst -C /mnt/user/appdata
  (.tar.gz: -z statt --zstd)

Verschlüsselte Archive (Endung .age) zuerst mit age entschlüsseln:
  age -d -i schluessel.txt appdata.tar.zst.age | tar --zstd -xpf - -C /mnt/user/appdata

Danach: Array starten, Docker/VM-Dienst aktivieren, Container über
Apps -> "Previous Apps" neu installieren.
"""


def run_backup(job, cfg, item_ids, selection=None):
    selection = selection or {}
    items = [i for i in cfg["items"] if i["id"] in item_ids]
    if not items:
        raise RuntimeError("Keine Quellen ausgewählt.")
    dest = cfg["destination"]
    host = hostname()
    while True:
        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        final = os.path.join(backup_root(cfg), host, ts)
        part = final + ".partial"
        if not os.path.exists(final) and not os.path.exists(part):
            break
        time.sleep(1)       # gleicher Sekundenstempel -> auf die nächste Sekunde warten
    os.makedirs(part, exist_ok=True)
    comp_cmd, ext = compressor(cfg.get("compression", "zstd"))
    comp_ext = ext[len(".tar"):]      # ".zst" | ".gz" | ""
    enc_cfg = cfg.get("encryption") or {}
    recipient = enc_cfg.get("recipient") if enc_cfg.get("enabled") else None
    if recipient:
        if not which("age"):
            raise RuntimeError("Verschlüsselung ist aktiv, aber 'age' ist nicht installiert.")
        if not AGE_RE.match(recipient):
            raise RuntimeError("Der öffentliche Schlüssel in den Einstellungen ist ungültig.")
        ext += ".age"
        job.say("Verschlüsselung: age (öffentlicher Schlüssel …%s)" % recipient[-8:])
    job.say("Ziel: %s" % final)
    job.say("Kompression: %s" % (comp_cmd[0] if comp_cmd else "keine"))

    # Sicherheitsprüfung: Ziel darf nicht innerhalb einer Quelle liegen.
    real_dest = os.path.realpath(dest)
    for it in items:
        src = os.path.realpath(it["path"])
        if real_dest == src or real_dest.startswith(src.rstrip("/") + "/"):
            raise RuntimeError("Das Ziel liegt innerhalb der Quelle '%s' – das würde sich selbst sichern." % it["id"])

    ids = {i["id"] for i in items}
    stopped_c, stopped_v = [], []
    manifest_items = []
    db_entries = []
    try:
        dbc = cfg.get("db_dumps") or {}
        if dbc.get("enabled") and "appdata" in ids:
            import dbdump
            job.step = "Datenbanken sichern"
            app_item = next(i for i in items if i["id"] == "appdata")
            db_entries = dbdump.dump_all(job, os.path.join(part, "db"), comp_cmd, comp_ext,
                                         recipient, dbc, app_item["path"])
        if cfg.get("stop_containers") and ids & {"appdata", "dockerimg"}:
            job.step = "Container stoppen"
            stop_containers(job, stopped_c)
        if cfg.get("stop_vms") and ids & {"domains", "libvirt"}:
            job.step = "VMs herunterfahren"
            stop_vms(job, stopped_v)

        # Größen vorab ermitteln -> Gesamtfortschritt und Restzeit in Bytes
        plan = []
        for it in items:
            job.check()
            src = it["path"]
            if not os.path.isdir(src):
                job.say("Übersprungen: %s existiert nicht (%s)" % (it["id"], src), "warn")
                continue
            members = None
            if selection.get(it["id"]) is not None:
                members = []
                for m in selection[it["id"]]:
                    if m in ("", ".", "..") or "/" in m or not os.path.isdir(os.path.join(src, m)):
                        raise RuntimeError("Ungültige Auswahl in %s: %r" % (it["id"], m))
                    members.append(m)
                if not members:
                    job.say("Übersprungen: %s – nichts ausgewählt" % it["id"], "warn")
                    continue
            job.step = "Ermittle Größen …"
            if members is None:
                total = SIZES.measure(it["id"], src)
            else:
                total = sum(SIZES.measure(it["id"] + "/" + m, os.path.join(src, m)) for m in members)
            plan.append((it, members, total))
        grand = sum(p[2] for p in plan) or 1
        job.report(0, grand)
        job.say("Gesamtumfang ca. %s" % human(grand))
        done_base = 0
        t_start = time.time()

        for it, members, total in plan:
            job.check()
            job.step = it["label"]
            src = it["path"]
            job.say("Sichere %s%s …" % (it["id"], " (%d Ordner)" % len(members) if members is not None else ""))

            def prog(raw, tot, base=done_base, total=total):
                job.report(base + min(raw, total or raw), grand)

            out = os.path.join(part, it["id"] + ext)
            t0 = time.time()
            res = create_archive(job, src, out, it.get("exclude", []), it.get("sparse", False),
                                 comp_cmd, total, prog, members, recipient)
            done_base += max(total, res["bytes_raw"] if not total else 0)
            job.report(min(done_base, grand), grand)
            job.say("  fertig: %s (%.0fs)" % (human(res["bytes_stored"]), time.time() - t0))
            entry = {"id": it["id"], "label": it["label"], "source": src, "file": it["id"] + ext,
                     "exclude": it.get("exclude", []), **res, "encrypted": bool(recipient),
                     "dirs": members if members is not None else list_children(src)}
            if members is not None:
                entry["include"] = members
            manifest_items.append(entry)

        if not manifest_items:
            raise RuntimeError("Nichts gesichert – keine der Quellen existiert.")

        job.step = "Inventar & Manifest"
        inv = inventory()
        if which("virsh") and inv["vms"]:
            xdir = os.path.join(part, "vm-xml")
            os.makedirs(xdir, exist_ok=True)
            for vm in inv["vms"]:
                rc, xml = _run(["virsh", "dumpxml", vm["name"]])
                if rc == 0:
                    with open(os.path.join(xdir, vm["name"] + ".xml"), "w") as f:
                        f.write(xml)
        created = iso_local()
        manifest = {"format": 1, "created": created, "host": host,
                    "unraid_version": unraid_version(), "items": manifest_items, "inventory": inv}
        if recipient:
            manifest["encryption"] = {"scheme": "age", "recipient": recipient}
        if db_entries:
            manifest["databases"] = db_entries
        with open(os.path.join(part, "manifest.json"), "w") as f:
            json.dump(manifest, f, indent=2)
        try:
            import steckbrief
            steckbrief.generate(manifest, os.path.join(part, "steckbrief.html"))
        except Exception as e:  # noqa  – Steckbrief ist nice-to-have
            job.say("Steckbrief konnte nicht erstellt werden: %s" % e, "warn")
        with open(os.path.join(part, "RESTORE.txt"), "w") as f:
            f.write(RESTORE_TXT.format(created=created, host=host, version=manifest["unraid_version"] or "?"))
        os.rename(part, final)
        dur = max(time.time() - t_start, 1)
        job.result = {"name": "%s/%s" % (host, ts),
                      "bytes": sum(i["bytes_stored"] for i in manifest_items),
                      "avg_speed": sum(i["bytes_raw"] for i in manifest_items) / dur}
        job.say("Backup abgeschlossen: %s" % human(job.result["bytes"]))
        apply_retention(job, cfg)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    finally:
        if stopped_v:
            start_vms(job, stopped_v)
        if stopped_c:
            start_containers(job, stopped_c)


# --------------------------------------------------------------------------
# Restore / Verify
# --------------------------------------------------------------------------
def run_restore(job, cfg, name, selections, key_text=None):
    bdir = resolve_backup(cfg, name)
    manifest = load_manifest(cfg, name)
    by_id = {i["id"]: i for i in manifest["items"]}
    n = len(selections)
    if not n:
        raise RuntimeError("Nichts ausgewählt.")
    keyfile = None
    need_key = any(by_id.get(x["id"], {}).get("encrypted") for x in selections)
    if need_key:
        if not key_text or "AGE-SECRET-KEY-" not in key_text:
            raise RuntimeError("Dieses Backup ist verschlüsselt – bitte den privaten Schlüssel angeben.")
        base_dir = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        fd, keyfile = tempfile.mkstemp(prefix="ubkey-", dir=base_dir)
        with os.fdopen(fd, "w") as kf:
            kf.write(key_text.strip() + "\n")
        os.chmod(keyfile, 0o600)
    try:
        _restore(job, cfg, bdir, manifest, by_id, selections, keyfile)
    finally:
        if keyfile:
            try:
                os.unlink(keyfile)
            except OSError:
                pass


def _restore(job, cfg, bdir, manifest, by_id, selections, keyfile):
    n = len(selections)
    if keyfile:
        job.step = "Prüfe Schlüssel"
        for x in selections:
            it_ = by_id.get(x["id"], {})
            if it_.get("encrypted") and not check_key(keyfile, os.path.join(bdir, it_["file"])):
                raise RuntimeError("Der Schlüssel passt nicht zu diesem Backup.")
    sizes = {i["id"]: os.path.getsize(os.path.join(bdir, i["file"])) for i in manifest["items"]
             if os.path.isfile(os.path.join(bdir, i["file"]))}
    grand = sum(sizes.get(s_["id"], 0) for s_ in selections) or 1
    base = 0
    job.report(0, grand)
    for idx, sel in enumerate(selections):
        job.check()
        it = by_id.get(sel["id"])
        if not it:
            raise RuntimeError("Unbekanntes Element: %s" % sel["id"])
        target = sel.get("target") or it["source"]
        if not os.path.isabs(target):
            raise RuntimeError("Zielpfad muss absolut sein: %s" % target)
        only = [m for m in sel.get("only", []) if m.strip()]
        for m in only:
            if ".." in m.split("/"):
                raise RuntimeError("Ungültiger Teilpfad")
        job.step = "Stelle wieder her: %s" % it["label"]
        job.say("Stelle %s nach %s wieder her%s" % (it["id"], target, " (nur %s)" % ", ".join(only) if only else ""))
        os.makedirs(target, exist_ok=True)
        flash = it["id"] == "flash"
        if only and not flash and sel.get("rename_existing", True):
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            for m in only:
                cur = os.path.join(target, m[2:] if m.startswith("./") else m)
                if os.path.isdir(cur) and not os.path.islink(cur):
                    keep = "%s.pre-restore-%s" % (cur, stamp)
                    os.rename(cur, keep)
                    job.say("Vorhandenes %s gesichert als %s" % (os.path.basename(cur), os.path.basename(keep)))
        if flash:
            cfgdir = os.path.join(target, "config")
            if os.path.isdir(cfgdir) and os.listdir(cfgdir):
                bak = cfgdir + ".pre-restore-" + datetime.datetime.now().strftime("%H%M%S")
                job.say("Bestehende config wird gesichert nach %s" % bak)
                shutil.copytree(cfgdir, bak)

        def prog(done, total, base=base):
            job.report(base + done, grand)

        extract_archive(job, os.path.join(bdir, it["file"]), target, only, flash, prog, it.get("sha256"), keyfile)
        base += sizes.get(it["id"], 0)
        job.say("  fertig: %s" % it["id"])
    job.progress = 100
    job.say("Wiederherstellung abgeschlossen. Siehe Anleitung für die nächsten Schritte.")


def run_restore_db(job, cfg, name, file, key_text=None, target=None):
    """Spielt einen einzelnen Datenbank-Dump aus dem Backup zurück."""
    import dbdump
    bdir = resolve_backup(cfg, name)
    manifest = load_manifest(cfg, name)
    entry = next((d for d in manifest.get("databases", []) if d.get("file") == file and d.get("ok")), None)
    if not entry:
        raise RuntimeError("Dump nicht gefunden.")
    keyfile = None
    if entry.get("encrypted"):
        if not key_text or "AGE-SECRET-KEY-" not in key_text:
            raise RuntimeError("Dieser Dump ist verschlüsselt – bitte den privaten Schlüssel angeben.")
        base_dir = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        fd, keyfile = tempfile.mkstemp(prefix="ubkey-", dir=base_dir)
        with os.fdopen(fd, "w") as kf:
            kf.write(key_text.strip() + "\n")
        os.chmod(keyfile, 0o600)
    try:
        job.step = "Stelle Datenbank wieder her: %s" % (entry.get("container") or entry.get("source"))
        job.say("Spiele %s ein …" % entry["file"])
        dbdump.restore_dump(job, bdir, entry, keyfile, decompressor(entry["file"]), target)
        job.progress = 100
        job.say("Datenbank wiederhergestellt.")
    finally:
        if keyfile:
            try:
                os.unlink(keyfile)
            except OSError:
                pass


def run_verify(job, cfg, name):
    bdir = resolve_backup(cfg, name)
    manifest = load_manifest(cfg, name)
    items = list(manifest["items"]) + [dict(d, id="db:" + (d.get("container") or os.path.basename(d.get("source", "")))) 
                                       for d in manifest.get("databases", []) if d.get("ok")]
    bad = 0
    grand = sum(i.get("bytes_stored", 0) for i in items) or 1
    base = 0
    job.report(0, grand)
    for idx, it in enumerate(items):
        job.check()
        job.step = "Prüfe %s" % it["id"]
        p = os.path.join(bdir, it["file"])
        if not os.path.isfile(p):
            job.say("%s: Datei fehlt!" % it["id"], "error")
            bad += 1
            continue
        h = hashlib.sha256()
        total = os.path.getsize(p)
        done = 0
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                job.check()
                h.update(chunk)
                done += len(chunk)
                job.report(base + done, grand)
        base += total
        ok = h.hexdigest() == it.get("sha256")
        job.say("%s: %s" % (it["id"], "OK" if ok else "PRÜFSUMME FALSCH"), "info" if ok else "error")
        bad += 0 if ok else 1
    if bad:
        raise RuntimeError("%d Archiv(e) fehlerhaft." % bad)
    job.say("Alle Archive sind intakt.")


# --------------------------------------------------------------------------
# Restore-Test: Backup wirklich lesen, nicht nur die Prüfsumme bilden
# --------------------------------------------------------------------------
LS_RE = re.compile(r"^(\S{10})\s+\S+\s+(\d+)\s+\d{4}-\d\d-\d\d\s+\d\d:\d\d(?::\d\d)?\s(.*)$")
MAX_SAMPLE_BYTES = 64 << 20


def _sha256_of(job, path, cb=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            job.check()
            h.update(chunk)
            if cb:
                cb(len(chunk))
    return h.hexdigest()


def _stream_stages(job, path, keyfile, encrypted, errf):
    """Datei -> [age -d] -> [Dekompression]. Gibt (stdout_der_letzten_stufe, procs) zurück."""
    src = open(path, "rb")
    prev, procs = src, []
    if encrypted:
        p = job.track(subprocess.Popen(["age", "-d", "-i", keyfile], stdin=prev, stdout=subprocess.PIPE, stderr=errf))
        prev.close()
        prev, procs = p.stdout, procs + [p]
    dc = decompressor(path)
    if dc:
        p = job.track(subprocess.Popen(dc, stdin=prev, stdout=subprocess.PIPE, stderr=errf))
        prev.close()
        prev, procs = p.stdout, procs + [p]
    return prev, procs


def _test_tar(job, path, keyfile, encrypted, stored, sample_n, max_deep):
    """Liest das ganze Archiv (bei sehr großen die ersten Einträge) und entpackt Stichproben.
    -> dict(entries, sampled, partial)"""
    import random
    limit = None if stored <= max_deep else 20000
    errf = tempfile.TemporaryFile()
    verbose = TAR_GNU
    out, procs = _stream_stages(job, path, keyfile, encrypted, errf)
    lst = job.track(subprocess.Popen(["tar", "-tvf" if verbose else "-tf", "-"] + (["--utc"] if verbose else []),
                                     stdin=out, stdout=subprocess.PIPE, stderr=errf))
    out.close()
    entries, seen, sample = 0, 0, []
    cut = False
    for raw_line in iter(lst.stdout.readline, b""):
        job.check()
        line = raw_line.decode("utf-8", "replace").rstrip("\n")
        entries += 1
        name, size = line, None
        if verbose:
            m = LS_RE.match(line)
            if not m or m.group(1)[0] != "-":
                name = None
            else:
                name, size = m.group(3), int(m.group(2))
                if size > MAX_SAMPLE_BYTES:
                    name = None
        elif line.endswith("/"):
            name = None
        if name:
            seen += 1
            if len(sample) < sample_n:
                sample.append((name, size))
            else:
                j = random.randrange(seen)
                if j < sample_n:
                    sample[j] = (name, size)
        if limit and entries >= limit:
            cut = True
            break
    if cut:
        for p in [lst] + procs:
            try:
                p.kill()
            except OSError:
                pass
    lst.stdout.close()
    for p in [lst] + procs:
        p.wait()
    if not cut:
        bad = [p.returncode for p in [lst] + procs if p.returncode != 0]
        if bad:
            errf.seek(0)
            msg = errf.read().decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError("Archiv nicht lesbar (Codes %s): %s" % (bad, msg[0] if msg else "unbekannter Fehler"))
    errf.close()
    if entries == 0:
        raise RuntimeError("Archiv ist leer")

    extracted = 0
    if sample:
        tmp = tempfile.mkdtemp(prefix="ubtest-", dir="/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None)
        try:
            lf = os.path.join(tmp, "list.txt")
            with open(lf, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write("\n".join(n for n, _ in sample) + "\n")
            xdir = os.path.join(tmp, "x")
            os.makedirs(xdir)
            errf = tempfile.TemporaryFile()
            out, procs = _stream_stages(job, path, keyfile, encrypted, errf)
            cmd = ["tar", "-xf", "-", "-C", xdir, "-T", lf] + (["--no-wildcards", "--occurrence=1"] if TAR_GNU else [])
            x = job.track(subprocess.Popen(cmd, stdin=out, stdout=subprocess.DEVNULL, stderr=errf))
            out.close()
            x.wait()
            for p in procs:
                if x.returncode == 0:
                    p.wait()
                else:
                    p.kill()
                    p.wait()
            if x.returncode != 0:
                errf.seek(0)
                msg = errf.read().decode("utf-8", "replace").strip().splitlines()
                raise RuntimeError("Entpacken der Stichprobe fehlgeschlagen: %s" % (msg[0] if msg else x.returncode))
            for name, size in sample:
                rel = name[2:] if name.startswith("./") else name
                p_ = os.path.join(xdir, rel)
                if not os.path.isfile(p_):
                    raise RuntimeError("Stichprobe fehlt nach dem Entpacken: %s" % name)
                if size is not None and os.path.getsize(p_) != size:
                    raise RuntimeError("Stichprobe hat falsche Größe (%d statt %d Bytes): %s" % (os.path.getsize(p_), size, name))
                extracted += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return {"entries": entries, "sampled": extracted, "partial": cut}


def _test_db(job, entry, bdir, keyfile):
    path = os.path.join(bdir, entry["file"])
    errf = tempfile.TemporaryFile()
    out, procs = _stream_stages(job, path, keyfile, bool(entry.get("encrypted")), errf)
    head, size = b"", 0
    tmpf = None
    try:
        if entry.get("kind") == "sqlite":
            fd, tmpf = tempfile.mkstemp(prefix="ubtest-", suffix=".db")
            os.close(fd)
        with open(tmpf, "wb") if tmpf else open(os.devnull, "wb") as sink:
            for chunk in iter(lambda: out.read(CHUNK), b""):
                job.check()
                if len(head) < 4096:
                    head += chunk[:4096 - len(head)]
                size += len(chunk)
                sink.write(chunk)
        for p in procs:
            p.wait()
        if any(p.returncode != 0 for p in procs):
            errf.seek(0)
            msg = errf.read().decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError("nicht lesbar: %s" % (msg[0] if msg else "Fehler beim Entschlüsseln/Entpacken"))
        if size == 0:
            raise RuntimeError("Dump ist leer")
        if entry.get("kind") == "sqlite":
            if not head.startswith(b"SQLite format 3\x00"):
                raise RuntimeError("keine SQLite-Datenbank")
            if which("sqlite3"):
                r = subprocess.run(["sqlite3", tmpf, "PRAGMA integrity_check"], capture_output=True, text=True, timeout=1800)
                if r.stdout.strip() != "ok":
                    raise RuntimeError("SQLite-Prüfung: %s" % (r.stdout.strip() or r.stderr.strip())[:200])
        elif b"dump" not in head.lower():
            raise RuntimeError("sieht nicht wie ein SQL-Dump aus")
    finally:
        errf.close()
        if tmpf:
            try:
                os.unlink(tmpf)
            except OSError:
                pass
    return {"bytes": size}


def run_restore_test(job, cfg, name=None, key_text=None):
    """Prüft ein Backup (Standard: das neueste dieses Rechners):
    1. SHA-256 jeder Datei, 2. Archive komplett lesen, 3. Stichproben entpacken und Größe prüfen,
    4. Datenbank-Dumps lesen (SQLite: integrity_check).
    Verschlüsselte Backups lassen sich ohne privaten Schlüssel nur per Prüfsumme testen."""
    rt = cfg.get("restore_test") or {}
    sample_n = max(1, min(100, int(rt.get("sample", 10) or 10)))
    max_deep = max(1, int(rt.get("max_deep_gb", 50) or 50)) << 30
    if not name:
        mine = [b for b in list_backups(cfg) if b["host"] == hostname()] or list_backups(cfg)
        if not mine:
            raise RuntimeError("Es gibt noch kein Backup zum Testen.")
        if rt.get("which") == "random" and len(mine) > 1:
            import random
            name = random.choice(mine)["name"]
        else:
            name = mine[0]["name"]
    bdir = resolve_backup(cfg, name)
    manifest = load_manifest(cfg, name)
    work = [("archiv", i) for i in manifest["items"]] + [("db", d) for d in manifest.get("databases", []) if d.get("ok")]
    failed_dbs = [d for d in manifest.get("databases", []) if not d.get("ok")]
    job.say("Teste Backup %s (%d Archive, %d Datenbank-Dumps)" % (name, len(manifest["items"]), len(work) - len(manifest["items"])))
    keyfile = None
    if key_text and "AGE-SECRET-KEY-" in key_text:
        base_dir = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        fd, keyfile = tempfile.mkstemp(prefix="ubkey-", dir=base_dir)
        with os.fdopen(fd, "w") as kf:
            kf.write(key_text.strip() + "\n")
        os.chmod(keyfile, 0o600)
    grand = sum(e.get("bytes_stored", 0) for _, e in work) or 1
    job.report(0, grand)
    done = 0
    problems, summary = [], {"backup": name, "archives": 0, "dumps": 0, "checksum_only": 0, "files_sampled": 0, "entries": 0}
    try:
        for kind, e in work:
            job.check()
            label = e["id"] if kind == "archiv" else e["file"]
            job.step = "Teste %s" % label
            path = os.path.join(bdir, e["file"])
            if not os.path.isfile(path):
                problems.append("%s: Datei fehlt" % label)
                job.say("%s: Datei fehlt!" % label, "error")
                continue
            try:
                acc = [done]

                def tick(n, acc=acc):
                    acc[0] += n
                    job.report(min(acc[0], grand), grand)
                got = _sha256_of(job, path, tick)
                if e.get("sha256") and got != e["sha256"]:
                    raise RuntimeError("Prüfsumme stimmt nicht")
                if e.get("encrypted") and not keyfile:
                    summary["checksum_only"] += 1
                    job.say("%s: Prüfsumme OK (verschlüsselt – Inhalt ohne privaten Schlüssel nicht prüfbar)" % label, "warn")
                else:
                    if e.get("encrypted") and not check_key(keyfile, path):
                        raise RuntimeError("Der Schlüssel passt nicht zu diesem Backup")
                    if kind == "archiv":
                        r = _test_tar(job, path, keyfile, bool(e.get("encrypted")), e.get("bytes_stored", 0), sample_n, max_deep)
                        summary["archives"] += 1
                        summary["files_sampled"] += r["sampled"]
                        summary["entries"] += r["entries"]
                        job.say("%s: OK – %d Einträge gelesen%s, %d Stichproben entpackt" % (
                            label, r["entries"], " (nur die ersten, Archiv sehr groß)" if r["partial"] else "", r["sampled"]))
                    else:
                        _test_db(job, e, bdir, keyfile)
                        summary["dumps"] += 1
                        job.say("%s: OK – Dump lesbar" % label)
            except Cancelled:
                raise
            except Exception as ex:  # noqa
                problems.append("%s: %s" % (label, ex))
                job.say("%s: FEHLER – %s" % (label, ex), "error")
            done += e.get("bytes_stored", 0)
            job.report(done, grand)
    finally:
        if keyfile:
            try:
                os.unlink(keyfile)
            except OSError:
                pass
    for d in failed_dbs:
        job.say("Hinweis: Beim Backup schlug der Dump von %s fehl: %s" % (d.get("container") or d.get("source"), d.get("error")), "warn")
    summary["problems"] = problems
    job.result = summary
    if problems:
        raise RuntimeError("Restore-Test fehlgeschlagen: %s" % "; ".join(problems[:3]) + (" …" if len(problems) > 3 else ""))
    job.say("Restore-Test bestanden.%s" % (
        "" if not summary["checksum_only"] else " (%d verschlüsselte Datei(en) nur per Prüfsumme)" % summary["checksum_only"]))
