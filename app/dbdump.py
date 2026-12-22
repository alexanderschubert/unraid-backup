"""Datenbank-Dumps laufender Container (PostgreSQL, MariaDB/MySQL) und optional SQLite-Dateien.

Eine Dateikopie einer laufenden Datenbank ist oft unbrauchbar. Ein Dump ist konsistent und
lässt sich auch in eine neuere Version einspielen. Die Dumps liegen im Backup unter db/ und
werden – wie die Archive – komprimiert und (falls aktiv) mit age verschlüsselt.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time

import engine as U

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

# Erkennung am Image-Namen (ohne Registry/Tag)
KINDS = [
    ("postgres", re.compile(r"(^|/)(postgres|postgis|pgvector|timescaledb|tensorchord/pgvecto-rs|immich-app/postgres)[^/]*$|postgresql", re.I)),
    ("mysql", re.compile(r"(^|/)(mariadb|mysql|percona)[^/]*$|linuxserver/(mariadb|mysql)", re.I)),
]

PG_CMD = 'exec pg_dumpall -U "${POSTGRES_USER:-postgres}"'
MY_CMD = ('pw="${MARIADB_ROOT_PASSWORD:-$MYSQL_ROOT_PASSWORD}"; '
          'd="$(command -v mariadb-dump || command -v mysqldump)"; [ -n "$d" ] || { echo "kein mysqldump/mariadb-dump im Container" >&2; exit 127; }; '
          'MYSQL_PWD="$pw" exec "$d" -uroot --all-databases --single-transaction --routines --events')
PG_RESTORE = 'exec psql -U "${POSTGRES_USER:-postgres}" -d postgres -q'
MY_RESTORE = ('pw="${MARIADB_ROOT_PASSWORD:-$MYSQL_ROOT_PASSWORD}"; '
              'c="$(command -v mariadb || command -v mysql)"; [ -n "$c" ] || exit 127; MYSQL_PWD="$pw" exec "$c" -uroot')


def kind_of(image):
    for kind, rx in KINDS:
        if rx.search(image or ""):
            return kind
    return None


def find_containers(skip=()):
    """Laufende Datenbank-Container -> [{name, image, kind}]"""
    if not U.which("docker"):
        return []
    rc, out = U._run(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"])
    res = []
    for line in out.splitlines():
        name, _, image = line.partition("\t")
        k = kind_of(image)
        if k and name not in skip and NAME_RE.match(name):
            res.append({"name": name, "image": image, "kind": k})
    return res


def find_sqlite(root, limit=200, max_depth=6):
    """SQLite-Dateien unterhalb von root (Endung .db/.sqlite/.sqlite3 und passender Kopf)."""
    found = []
    base_depth = root.rstrip("/").count("/")
    for dp, dns, fns in os.walk(root):
        if dp.count("/") - base_depth >= max_depth:
            dns[:] = []
        dns[:] = [d for d in dns if not d.startswith(".")]
        for fn in fns:
            if not fn.lower().endswith((".db", ".sqlite", ".sqlite3")) or fn.endswith(("-wal", "-shm")):
                continue
            p = os.path.join(dp, fn)
            try:
                with open(p, "rb") as f:
                    if f.read(16) != b"SQLite format 3\x00":
                        continue
            except OSError:
                continue
            found.append(p)
            if len(found) >= limit:
                return found
    return found


def _pipe_to_file(job, first_cmd, comp_cmd, recipient, out, stdin_file=None):
    """first_cmd | [Kompression] | [age] -> out. Gibt (bytes, sha256, stderr_zeilen, rc_erste_stufe) zurück."""
    errf = tempfile.TemporaryFile()
    procs = []
    first = job.track(subprocess.Popen(first_cmd, stdin=stdin_file, stdout=subprocess.PIPE, stderr=errf))
    procs.append(first)
    prev = first.stdout
    for cmd in ([comp_cmd] if comp_cmd else []) + ([["age", "-r", recipient]] if recipient else []):
        p = job.track(subprocess.Popen(cmd, stdin=prev, stdout=subprocess.PIPE, stderr=errf))
        prev.close()
        prev = p.stdout
        procs.append(p)
    h = hashlib.sha256()
    size = 0
    with open(out, "wb") as f:
        for chunk in iter(lambda: prev.read(1 << 20), b""):
            job.check()
            f.write(chunk)
            h.update(chunk)
            size += len(chunk)
    for p in procs:
        p.wait()
    errf.seek(0)
    lines = errf.read().decode("utf-8", "replace").splitlines()
    errf.close()
    return size, h.hexdigest(), lines, [p.returncode for p in procs]


def dump_all(job, outdir, comp_cmd, comp_ext, recipient, cfg_db, appdata):
    """Erstellt alle Dumps. Fehler einzelner Dumps brechen das Backup nicht ab, werden aber gemeldet.
    -> Liste von Einträgen für das Manifest."""
    entries = []
    skip = set(cfg_db.get("skip") or [])
    targets = find_containers(skip)
    sqlite_files = find_sqlite(appdata) if cfg_db.get("sqlite") and os.path.isdir(appdata) else []
    if not targets and not sqlite_files:
        job.say("Keine Datenbank-Container gefunden – es werden keine Dumps erstellt.")
        return entries
    os.makedirs(outdir, exist_ok=True)
    ext = ".sql" + comp_ext  # comp_ext: ".zst" | ".gz" | ""
    if recipient:
        ext += ".age"

    for t in targets:
        job.check()
        job.step = "Datenbank sichern: %s" % t["name"]
        job.say("Dump %s (%s, %s) …" % (t["name"], t["kind"], t["image"]))
        script = PG_CMD if t["kind"] == "postgres" else MY_CMD
        fname = "%s.%s%s" % (t["name"], t["kind"], ext)
        out = os.path.join(outdir, fname)
        entry = {"kind": t["kind"], "container": t["name"], "image": t["image"], "file": "db/" + fname}
        try:
            size, sha, lines, rcs = _pipe_to_file(job, ["docker", "exec", t["name"], "sh", "-c", script],
                                                  comp_cmd, recipient, out)
            if rcs[0] != 0 or any(rc != 0 for rc in rcs[1:]):
                raise RuntimeError(lines[0] if lines else "Dump-Programm endete mit Code %s" % rcs[0])
            if size < 20:
                raise RuntimeError("Dump ist leer")
            entry.update({"bytes_stored": size, "sha256": sha, "encrypted": bool(recipient), "ok": True})
            job.say("  fertig: %s" % U.human(size))
        except U.Cancelled:
            raise
        except Exception as e:  # noqa
            try:
                os.unlink(out)
            except OSError:
                pass
            entry.update({"ok": False, "error": str(e)[:300]})
            job.say("  Dump von %s fehlgeschlagen: %s" % (t["name"], e), "warn")
        entries.append(entry)

    if sqlite_files and not U.which("sqlite3"):
        job.say("sqlite3 ist nicht installiert – SQLite-Dateien werden übersprungen.", "warn")
        sqlite_files = []
    for p in sqlite_files:
        job.check()
        rel = os.path.relpath(p, appdata)
        job.step = "SQLite sichern: %s" % rel
        fname = re.sub(r"[^A-Za-z0-9_.-]", "_", rel.replace("/", "__")) + ".sqlite" + comp_ext + (".age" if recipient else "")
        out = os.path.join(outdir, fname)
        entry = {"kind": "sqlite", "source": p, "file": "db/" + fname}
        tmpdir = tempfile.mkdtemp(prefix="ubsql-")
        try:
            snap = os.path.join(tmpdir, "snap.db")
            r = subprocess.run(["sqlite3", p, ".timeout 5000", ".backup '%s'" % snap],
                               capture_output=True, text=True, timeout=1800)
            if r.returncode != 0 or not os.path.isfile(snap):
                raise RuntimeError((r.stderr or "sqlite3 .backup fehlgeschlagen").strip()[:200])
            with open(snap, "rb") as sf:
                size, sha, lines, rcs = _pipe_to_file(job, ["cat"], comp_cmd, recipient, out, stdin_file=sf)
            if any(rc != 0 for rc in rcs):
                raise RuntimeError(lines[0] if lines else "Komprimieren fehlgeschlagen")
            entry.update({"bytes_stored": size, "sha256": sha, "encrypted": bool(recipient), "ok": True})
        except U.Cancelled:
            raise
        except Exception as e:  # noqa
            try:
                os.unlink(out)
            except OSError:
                pass
            entry.update({"ok": False, "error": str(e)[:300]})
            job.say("  SQLite %s fehlgeschlagen: %s" % (rel, e), "warn")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        entries.append(entry)
    if sqlite_files:
        job.say("SQLite: %d Datei(en) gesichert." % len([e for e in entries if e["kind"] == "sqlite" and e.get("ok")]))
    return entries


def restore_dump(job, bdir, entry, keyfile, decomp_cmd, target=None):
    """Spielt einen Dump zurück: SQL in den laufenden Container, SQLite als Datei nach target
    (Standard: Originalpfad; vorhandene Datei wird als .pre-restore-… behalten)."""
    path = os.path.join(bdir, entry["file"])
    if not os.path.isfile(path):
        raise RuntimeError("Dump-Datei fehlt: %s" % entry["file"])
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            job.check()
            h.update(chunk)
    if entry.get("sha256") and h.hexdigest() != entry["sha256"]:
        raise RuntimeError("Prüfsumme von %s stimmt nicht – Dump ist beschädigt." % entry["file"])
    if entry.get("encrypted") and not keyfile:
        raise RuntimeError("Dump ist verschlüsselt – privater Schlüssel nötig.")

    src = open(path, "rb")
    errf = tempfile.TemporaryFile()
    procs = []
    prev = src
    if entry.get("encrypted"):
        p = job.track(subprocess.Popen(["age", "-d", "-i", keyfile], stdin=prev, stdout=subprocess.PIPE, stderr=errf))
        procs.append(p)
        prev.close()
        prev = p.stdout
    if decomp_cmd:
        p = job.track(subprocess.Popen(decomp_cmd, stdin=prev, stdout=subprocess.PIPE, stderr=errf))
        procs.append(p)
        prev.close()
        prev = p.stdout
    try:
        if entry["kind"] == "sqlite":
            dest = target or entry["source"]
            if not os.path.isabs(dest):
                raise RuntimeError("Zielpfad muss absolut sein")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                keep = dest + ".pre-restore-" + time.strftime("%Y%m%d-%H%M%S")
                os.rename(dest, keep)
                job.say("Vorhandene Datei gesichert als %s" % os.path.basename(keep))
                for sfx in ("-wal", "-shm"):
                    if os.path.exists(dest + sfx):
                        os.rename(dest + sfx, keep + sfx)
            with open(dest, "wb") as out:
                shutil.copyfileobj(prev, out, 1 << 20)
        else:
            container = entry.get("container", "")
            if not NAME_RE.match(container):
                raise RuntimeError("Ungültiger Container-Name")
            script = PG_RESTORE if entry["kind"] == "postgres" else MY_RESTORE
            r = job.track(subprocess.Popen(["docker", "exec", "-i", container, "sh", "-c", script],
                                           stdin=prev, stdout=subprocess.DEVNULL, stderr=errf))
            prev.close()
            r.wait()
            errf.seek(0)
            msgs = errf.read().decode("utf-8", "replace").splitlines()
            # Meldungen wie "already exists" sind beim Einspielen in eine frische Instanz normal
            real = [m for m in msgs if "already exists" not in m]
            for m in real[:10]:
                job.say(m, "warn")
            if r.returncode != 0:
                raise RuntimeError("Einspielen in %s fehlgeschlagen (Code %s)%s" % (
                    container, r.returncode, ": " + real[0] if real else ""))
    finally:
        for p in procs:
            p.wait()
        errf.close()
    bad = [p.returncode for p in procs if p.returncode != 0]
    if bad:
        raise RuntimeError("Entschlüsseln/Entpacken fehlgeschlagen (Code %s)" % bad)


def dump_to_repo(job, repo, run_tag, host, cfg_db, appdata, only=None, sqlite_dirs=None):
    """Wie dump_all, aber direkt in ein restic-Repository (restic verschlüsselt). -> Manifest-Einträge.
    only: nur diese Datenbank-Container (None = alle). sqlite_dirs: nur hier nach SQLite suchen (None = appdata)."""
    import resticeng
    entries = []
    skip = set(cfg_db.get("skip") or [])
    targets = [t for t in find_containers(skip) if only is None or t["name"] in only]
    sqlite_files = []
    if cfg_db.get("sqlite"):
        for root in ([appdata] if sqlite_dirs is None else sqlite_dirs):
            if os.path.isdir(root):
                sqlite_files += find_sqlite(root)
    if not targets and not sqlite_files:
        job.say("Keine Datenbank in der Auswahl – es werden keine Dumps erstellt.")
        return entries
    for t in targets:
        job.check()
        job.step = "Datenbank sichern: %s" % t["name"]
        job.say("Dump %s (%s, %s) …" % (t["name"], t["kind"], t["image"]))
        fname = "/db/%s.%s.sql" % (t["name"], t["kind"])
        script = PG_CMD if t["kind"] == "postgres" else MY_CMD
        entry = {"kind": t["kind"], "container": t["name"], "image": t["image"], "file": fname, "encrypted": False}
        try:
            r = repo.backup_command(job, ["docker", "exec", t["name"], "sh", "-c", script], fname,
                                    [run_tag, "db:" + t["name"]], host)
            entry.update({"ok": True, "snapshot_id": r["snapshot_id"], "bytes_stored": r["bytes_processed"]})
            job.say("  fertig: %s" % U.human(r["bytes_processed"]))
        except U.Cancelled:
            raise
        except Exception as e:  # noqa
            entry.update({"ok": False, "error": str(e)[:300]})
            job.say("  Dump von %s fehlgeschlagen: %s" % (t["name"], e), "warn")
        entries.append(entry)
    if sqlite_files and not U.which("sqlite3"):
        job.say("sqlite3 ist nicht installiert – SQLite-Dateien werden übersprungen.", "warn")
        sqlite_files = []
    for p in sqlite_files:
        job.check()
        rel = os.path.relpath(p, appdata)
        job.step = "SQLite sichern: %s" % rel
        fname = "/db/" + re.sub(r"[^A-Za-z0-9_.-]", "_", rel.replace("/", "__")) + ".sqlite"
        entry = {"kind": "sqlite", "source": p, "file": fname, "encrypted": False}
        tmpdir = tempfile.mkdtemp(prefix="ubsql-")
        try:
            snap = os.path.join(tmpdir, "snap.db")
            r = subprocess.run(["sqlite3", p, ".timeout 5000", ".backup '%s'" % snap], capture_output=True, text=True, timeout=1800)
            if r.returncode != 0 or not os.path.isfile(snap):
                raise RuntimeError((r.stderr or "sqlite3 .backup fehlgeschlagen").strip()[:200])
            res = repo.backup_command(job, ["cat", snap], fname, [run_tag, "db:" + os.path.basename(p)], host)
            entry.update({"ok": True, "snapshot_id": res["snapshot_id"], "bytes_stored": res["bytes_processed"]})
        except U.Cancelled:
            raise
        except Exception as e:  # noqa
            entry.update({"ok": False, "error": str(e)[:300]})
            job.say("  SQLite %s fehlgeschlagen: %s" % (rel, e), "warn")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        entries.append(entry)
    return entries


def restore_from_repo(job, repo, entry, target=None):
    """Spielt einen Dump aus dem Repository zurück (SQL in den Container, SQLite als Datei)."""
    if not entry.get("snapshot_id"):
        raise RuntimeError("Dump nicht gefunden.")
    dump = repo.dump_stream(job, entry["snapshot_id"], entry["file"])
    try:
        if entry["kind"] == "sqlite":
            dest = target or entry["source"]
            if not os.path.isabs(dest):
                raise RuntimeError("Zielpfad muss absolut sein")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                keep = dest + ".pre-restore-" + time.strftime("%Y%m%d-%H%M%S")
                os.rename(dest, keep)
                job.say("Vorhandene Datei gesichert als %s" % os.path.basename(keep))
                for sfx in ("-wal", "-shm"):
                    if os.path.exists(dest + sfx):
                        os.rename(dest + sfx, keep + sfx)
            with open(dest, "wb") as out:
                shutil.copyfileobj(dump.stdout, out, 1 << 20)
        else:
            container = entry.get("container", "")
            if not NAME_RE.match(container):
                raise RuntimeError("Ungültiger Container-Name")
            script = PG_RESTORE if entry["kind"] == "postgres" else MY_RESTORE
            errf = tempfile.TemporaryFile()
            r = job.track(subprocess.Popen(["docker", "exec", "-i", container, "sh", "-c", script],
                                           stdin=dump.stdout, stdout=subprocess.DEVNULL, stderr=errf))
            dump.stdout.close()
            r.wait()
            errf.seek(0)
            msgs = [m for m in errf.read().decode("utf-8", "replace").splitlines() if "already exists" not in m]
            errf.close()
            for m in msgs[:10]:
                job.say(m, "warn")
            if r.returncode != 0:
                raise RuntimeError("Einspielen in %s fehlgeschlagen (Code %s)%s" % (container, r.returncode, ": " + msgs[0] if msgs else ""))
    finally:
        try:
            dump.stdout.close()
        except OSError:
            pass
        dump.wait()
    if dump.returncode != 0 and not job._cancel.is_set():
        raise RuntimeError("restic dump fehlgeschlagen (Code %s)" % dump.returncode)
