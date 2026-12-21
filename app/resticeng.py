"""Dünne, getestete Hülle um restic: verschlüsselte, deduplizierte Backups mit Versionen.

Ein "Lauf" (Run) besteht aus mehreren Snapshots mit dem gemeinsamen Tag ``run:<Zeitstempel>``:
je Quelle ein Snapshot (``item:<id>``), je Datenbank-Dump einer (``db:<name>``) und zuletzt ein
Meta-Snapshot (``meta``) mit manifest.json, Steckbrief und VM-XMLs. Der Meta-Snapshot wird
zuletzt geschrieben: erst damit gilt ein Lauf als vollständig. Aufbewahrung und Löschen arbeiten
immer auf ganzen Läufen.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

RUN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
ID_RE = re.compile(r"^[0-9a-f]{8,64}$")
TAG_RE = re.compile(r"^[A-Za-z0-9_.:@/-]{1,120}$")


class ResticError(RuntimeError):
    def __init__(self, msg, code=None, kind=None):
        super().__init__(msg)
        self.code = code
        self.kind = kind          # "password" | "locked" | "missing" | None


def binary():
    return shutil.which("restic")


def version():
    try:
        out = subprocess.run([binary(), "version"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"restic (\d+\.\d+\.\d+)", out)
        return m.group(1) if m else None
    except (OSError, TypeError, subprocess.TimeoutExpired):
        return None


def classify(stderr):
    s = (stderr or "").lower()
    if "wrong password" in s or "no key found" in s:
        return "password"
    if "already locked" in s or "unable to create lock" in s:
        return "locked"
    if "is there a repository at" in s or "repository does not exist" in s or "config file does not exist" in s \
            or "unable to open config file" in s:
        return "missing"
    return None


def short_error(stderr):
    lines = [l.strip() for l in (stderr or "").splitlines() if l.strip()]
    lines = [l for l in lines if not l.lower().startswith(("fatal:", "using parent")) or len(lines) == 1] or lines
    return (lines[-1] if lines else "unbekannter Fehler")[:300]


class Repo:
    """url: restic-Repository (Pfad, s3:..., rclone:...). env/args kommen vom Ziel (siehe targets)."""

    def __init__(self, url, password_file, env=None, args=None, cache_dir=None):
        self.url = url
        self.password_file = password_file
        self.env = dict(env or {})
        self.args = list(args or [])
        self.cache_dir = cache_dir

    # -- Grundlagen ------------------------------------------------------
    def _env(self):
        e = dict(os.environ)
        e.update(self.env)
        e["RESTIC_PROGRESS_FPS"] = "2"
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)
            e["RESTIC_CACHE_DIR"] = self.cache_dir
        return e

    def cmd(self, *a, global_args=()):
        if not binary():
            raise ResticError("restic ist nicht installiert")
        return [binary(), "-r", self.url, "--password-file", self.password_file, *self.args, *global_args, *a]

    def run(self, *a, timeout=600, input_data=None):
        """Führt restic aus, gibt stdout zurück, wirft ResticError."""
        try:
            r = subprocess.run(self.cmd(*a), capture_output=True, env=self._env(), timeout=timeout, input=input_data)
        except subprocess.TimeoutExpired:
            raise ResticError("Zeitüberschreitung (restic %s)" % (a[0] if a else ""))
        if r.returncode != 0:
            err = r.stderr.decode("utf-8", "replace")
            raise ResticError(short_error(err), r.returncode, classify(err))
        return r.stdout

    def _popen(self, job, *a, stdin=None, stderr=None):
        p = subprocess.Popen(self.cmd(*a), stdin=stdin, stdout=subprocess.PIPE, stderr=stderr or subprocess.PIPE, env=self._env())
        return job.track(p) if job else p

    # -- Repository ------------------------------------------------------
    def exists(self):
        try:
            self.run("cat", "config", timeout=120)
            return True
        except ResticError as e:
            if e.kind == "missing":
                return False
            raise

    def init(self):
        self.run("init", timeout=300)

    def ensure(self):
        """-> True, wenn neu angelegt. Ein falsches Passwort bei vorhandenem Repository wirft ResticError(kind=password)."""
        if self.exists():
            return False
        self.init()
        return True

    def unlock(self):
        try:
            self.run("unlock", timeout=120)
        except ResticError:
            pass

    def key_add(self, new_password):
        fd, pf = tempfile.mkstemp(prefix="ubkey-")
        try:
            os.write(fd, new_password.encode())
            os.close(fd)
            self.run("key", "add", "--new-password-file", pf, timeout=300)
        finally:
            try:
                os.unlink(pf)
            except OSError:
                pass

    def key_count(self):
        return len(json.loads(self.run("key", "list", "--json", timeout=120) or b"[]"))

    # -- Sichern ---------------------------------------------------------
    def backup(self, job, path, tags, host, excludes=(), on_progress=None, only=None):
        """Sichert ein Verzeichnis (ggf. nur die Unterordner `only`). -> Zusammenfassung (dict).
        Exit-Code 3 (einzelne Dateien unlesbar) liefert trotzdem einen Snapshot und wird als Warnung gemeldet."""
        a = ["backup", "--json", "--host", host]
        for t in tags:
            a += ["--tag", t]
        for e in excludes:
            a += ["--exclude", e]
        listfile = None
        if only:
            fd, listfile = tempfile.mkstemp(prefix="ubfiles-")
            with os.fdopen(fd, "wb") as f:      # vollständige Pfade, NUL-getrennt
                f.write(("\0".join(os.path.join(path, m) for m in only) + "\0").encode("utf-8", "surrogateescape"))
            a += ["--files-from-raw", listfile]
        else:
            a += [path]
        try:
            return self._run_backup(job, a, None, on_progress)
        finally:
            if listfile:
                try:
                    os.unlink(listfile)
                except OSError:
                    pass

    def backup_command(self, job, producer_cmd, filename, tags, host, on_progress=None, env=None):
        """Sichert die Ausgabe eines Befehls (z. B. pg_dumpall) als Datei `filename`. Scheitert der Befehl,
        wird der Snapshot verworfen und ResticError geworfen."""
        a = ["backup", "--json", "--host", host, "--stdin", "--stdin-filename", filename]
        for t in tags:
            a += ["--tag", t]
        prod = subprocess.Popen(producer_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if job:
            job.track(prod)
        perr = []
        t_err = threading.Thread(target=lambda: perr.append(prod.stderr.read()), daemon=True)
        t_err.start()
        try:
            res = self._run_backup(job, a, prod.stdout, on_progress, close_stdin=False)
        finally:
            prod.stdout.close()
            prod.wait()
            t_err.join(timeout=5)
        if prod.returncode != 0:
            try:
                self.forget_ids([res["snapshot_id"]])
            except (ResticError, KeyError, UnboundLocalError):
                pass
            msg = (perr[0].decode("utf-8", "replace").strip().splitlines() or ["Befehl endete mit Code %s" % prod.returncode])[-1]
            raise ResticError(msg[:300], prod.returncode)
        return res

    def _run_backup(self, job, args, stdin, on_progress, close_stdin=True):
        data = stdin if isinstance(stdin, (bytes, bytearray)) else None
        p = self._popen(job, *args, stdin=subprocess.PIPE if data is not None else stdin)
        errf = []
        t_err = threading.Thread(target=lambda: errf.append(p.stderr.read()), daemon=True)
        t_err.start()
        if data is not None:
            def feed():
                try:
                    p.stdin.write(data)
                except (BrokenPipeError, OSError):
                    pass
                finally:
                    try:
                        p.stdin.close()
                    except OSError:
                        pass
            threading.Thread(target=feed, daemon=True).start()
        summary, warnings = None, []
        for raw in iter(p.stdout.readline, b""):
            if job:
                job.check()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            mt = m.get("message_type")
            if mt == "status" and on_progress:
                on_progress(m.get("bytes_done", 0), m.get("total_bytes", 0))
            elif mt == "summary":
                summary = m
            elif mt == "error":
                err = m.get("error") or {}
                warnings.append("%s: %s" % (m.get("item") or m.get("during") or "?", err.get("message") or err))
        p.wait()
        t_err.join(timeout=5)
        if job:
            job.check()
        stderr = (errf[0] if errf else b"").decode("utf-8", "replace")
        if p.returncode not in (0, 3) or not summary:
            raise ResticError(short_error(stderr) if stderr.strip() else "restic backup endete mit Code %s" % p.returncode,
                              p.returncode, classify(stderr))
        if p.returncode == 3 and not warnings:
            warnings.append("Einzelne Dateien konnten nicht gelesen werden.")
        return {"snapshot_id": summary.get("snapshot_id"), "bytes_processed": summary.get("total_bytes_processed", 0),
                "bytes_added": summary.get("data_added", 0), "files_new": summary.get("files_new", 0),
                "files_total": summary.get("total_files_processed", 0), "warnings": warnings}

    # -- Lesen -----------------------------------------------------------
    def snapshots(self, tags=None):
        a = ["snapshots", "--json"]
        for t in (tags or []):
            a += ["--tag", t]
        return json.loads(self.run(*a, timeout=300) or b"[]")

    def dump(self, snapshot, path, timeout=300):
        _check_id(snapshot)
        return self.run("dump", snapshot, path, timeout=timeout)

    def sample_files(self, job, snapshot, n, max_size=64 << 20, max_entries=300000):
        """Zufällige reguläre Dateien aus einem Snapshot (Reservoir-Auswahl über `restic ls`) -> [(pfad, größe)], Anzahl Einträge."""
        import random
        _check_id(snapshot)
        p = self._popen(job, "ls", "--json", snapshot)
        sample, seen, entries = [], 0, 0
        for raw in iter(p.stdout.readline, b""):
            if job:
                job.check()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if m.get("type") != "file" or not m.get("path"):
                continue
            entries += 1
            size, path = m.get("size", 0), m["path"]
            if 0 < size <= max_size and not any(ch in path for ch in "*?[]\\"):
                seen += 1
                if len(sample) < n:
                    sample.append((path, size))
                else:
                    j = random.randrange(seen)
                    if j < n:
                        sample[j] = (path, size)
            if entries >= max_entries:
                p.kill()
                break
        p.stdout.close()
        p.wait()
        return sample, entries

    def dump_stream(self, job, snapshot, path):
        """Startet `restic dump` und gibt den Prozess zurück (stdout = Inhalt). Aufrufer liest und wartet."""
        _check_id(snapshot)
        return self._popen(job, "dump", snapshot, path)

    def ls(self, snapshot, path="/", limit=5000):
        """Direkte Kinder von `path` in einem Snapshot -> [{name, type, size}]."""
        _check_id(snapshot)
        out = self.run("ls", "--json", snapshot, path, timeout=600)
        res, want = [], path.rstrip("/") or ""
        for raw in out.splitlines():
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            p = m.get("path")
            if not p or m.get("struct_type") == "snapshot" or m.get("message_type") == "snapshot":
                continue
            parent = os.path.dirname(p.rstrip("/")) or "/"
            if (parent.rstrip("/") or "") == want:
                res.append({"name": os.path.basename(p), "type": m.get("type"), "size": m.get("size", 0)})
                if len(res) >= limit:
                    break
        return res

    def restore(self, job, snapshot, target, subpath=None, include=(), on_progress=None, overwrite=None):
        """Stellt einen Snapshot (oder `snapshot:subpath`) nach `target` wieder her."""
        _check_id(snapshot)
        spec = snapshot + (":" + subpath if subpath else "")
        a = ["restore", "--json", spec, "--target", target]
        if overwrite in ("if-changed", "if-newer", "never"):       # "always" ist der Standard (und älteren restic-Versionen unbekannt)
            a += ["--overwrite", overwrite]
        for i in include:
            a += ["--include", i]
        p = self._popen(job, *a)
        errf = []
        t_err = threading.Thread(target=lambda: errf.append(p.stderr.read()), daemon=True)
        t_err.start()
        for raw in iter(p.stdout.readline, b""):
            if job:
                job.check()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if m.get("message_type") == "status" and on_progress:
                on_progress(m.get("bytes_restored", 0), m.get("total_bytes", 0))
        p.wait()
        t_err.join(timeout=5)
        if job:
            job.check()
        if p.returncode != 0:
            err = (errf[0] if errf else b"").decode("utf-8", "replace")
            raise ResticError(short_error(err), p.returncode, classify(err))

    def check(self, read_data_subset=None, timeout=3600):
        a = ["check"]
        if read_data_subset:
            a += ["--read-data-subset", read_data_subset]
        self.run(*a, timeout=timeout)

    # -- Löschen ---------------------------------------------------------
    def forget_ids(self, ids, prune=False):
        ids = [i for i in ids if ID_RE.match(i)]
        if not ids:
            return
        self.run("forget", *(["--prune"] if prune else []), *ids, timeout=7200)

    def prune(self):
        self.run("prune", timeout=7200)


def _check_id(s):
    if not ID_RE.match(s or "") and s != "latest":
        raise ResticError("Ungültige Snapshot-ID")


# --------------------------------------------------------------------------
# Läufe (Runs)
# --------------------------------------------------------------------------
def run_tag(ts):
    return "run:" + ts


def tag_value(snap, prefix):
    for t in snap.get("tags") or []:
        if t.startswith(prefix + ":"):
            return t[len(prefix) + 1:]
    return None


def group_runs(snaps):
    """Snapshots -> {ts: [snap, ...]} (nur Snapshots mit gültigem run-Tag)."""
    runs = {}
    for s in snaps:
        ts = tag_value(s, "run")
        if ts and RUN_RE.match(ts):
            runs.setdefault(ts, []).append(s)
    return runs


def complete_runs(snaps):
    """Nur Läufe mit Meta-Snapshot, neueste zuerst -> [(ts, [snaps], meta_snap)]"""
    out = []
    for ts, ss in group_runs(snaps).items():
        meta = next((s for s in ss if "meta" in (s.get("tags") or [])), None)
        if meta:
            out.append((ts, ss, meta))
    out.sort(key=lambda r: r[0], reverse=True)
    return out


def select_keep(timestamps, keep_last=7, keep_daily=0, keep_weekly=0, keep_monthly=0):
    """Welche Läufe bleiben? timestamps: 'YYYY-MM-DD_HHMMSS'. keep_last=0 und sonst nichts -> alle behalten."""
    import datetime
    if not (keep_last or keep_daily or keep_weekly or keep_monthly):
        return set(timestamps)
    ts_sorted = sorted(timestamps, reverse=True)
    keep = set(ts_sorted[:keep_last]) if keep_last else set()

    def bucket(fn, n):
        seen = []
        for ts in ts_sorted:
            d = datetime.datetime.strptime(ts, "%Y-%m-%d_%H%M%S")
            k = fn(d)
            if k not in seen:
                seen.append(k)
                if len(seen) <= n:
                    keep.add(ts)       # neuester Lauf des Zeitraums

    if keep_daily:
        bucket(lambda d: d.date(), keep_daily)
    if keep_weekly:
        bucket(lambda d: d.isocalendar()[:2], keep_weekly)
    if keep_monthly:
        bucket(lambda d: (d.year, d.month), keep_monthly)
    return keep


def plan_of(snap):
    return tag_value(snap, "plan") or "standard"


def runs_to_forget(snaps, **policy):
    """-> (zu löschende Snapshot-IDs, gelöschte Lauf-Zeitstempel). Unvollständige Läufe (ohne Meta) werden
    erst gelöscht, wenn sie älter als ein Tag sind (könnten sonst gerade entstehen)."""
    import datetime
    comp = complete_runs(snaps)
    parts = {}                                    # Aufbewahrung getrennt je Plan (Zeitplan), damit z. B. stündliche
    for ts, _, meta in comp:                      # Läufe die täglichen nicht verdrängen
        parts.setdefault(plan_of(meta), []).append(ts)
    keep = set()
    for tss in parts.values():
        keep |= select_keep(tss, **policy)
    drop_ts = [ts for ts, _, _ in comp if ts not in keep]
    ids = []
    runs = group_runs(snaps)
    for ts in drop_ts:
        ids += [s["id"] for s in runs[ts]]
    done = {ts for ts, _, _ in comp}
    cutoff = datetime.datetime.now() - datetime.timedelta(days=1)
    for ts, ss in runs.items():
        if ts not in done and datetime.datetime.strptime(ts, "%Y-%m-%d_%H%M%S") < cutoff:
            ids += [s["id"] for s in ss]
            drop_ts.append(ts)
    return ids, sorted(drop_ts)
