"""Backup-Läufe mit restic: sichern, auflisten, wiederherstellen, prüfen, löschen (über alle Ziele)."""
import datetime
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time

import engine
import resticeng as R
import targets as T

CONFIG_DIR = engine.env("UB_CONFIG_DIR", "/config")
NAME_RE = re.compile(r"^@([a-z0-9][a-z0-9_-]{0,23})/(\d{4}-\d{2}-\d{2}_\d{6})$")
_cache = {}
_cache_lock = threading.Lock()
CACHE_TTL = 20
META_DIR = "/tmp/ub-meta"      # fester Pfad: so liegen manifest.json & Co. in jedem Meta-Snapshot unter demselben Pfad


def configure(config_dir):
    global CONFIG_DIR
    CONFIG_DIR = config_dir


# --------------------------------------------------------------------------
# Passwort und Notfallschlüssel
# --------------------------------------------------------------------------
def _p(name):
    return os.path.join(CONFIG_DIR, name)


def _write_secret(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def passfile():
    """Backup-Passwort (wird beim ersten Gebrauch erzeugt). Liegt in /config, nicht im Backup-Ziel."""
    path = _p("restic.pass")
    if not os.path.isfile(path):
        _write_secret(path, secrets.token_urlsafe(36) + "\n")
    return path


def has_passfile():
    return os.path.isfile(_p("restic.pass"))


def emergency_exists():
    return os.path.isfile(_p("emergency.key"))


def read_emergency():
    try:
        with open(_p("emergency.key")) as f:
            return f.read().strip()
    except OSError:
        return None


def make_emergency_key():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(6))


def create_emergency(cfg, rotate=False):
    """Erzeugt den Notfallschlüssel und fügt ihn allen erreichbaren Repositories hinzu. -> (Schlüssel, Fehler je Ziel)."""
    if emergency_exists() and not rotate:
        raise RuntimeError("Es gibt bereits einen Notfallschlüssel.")
    key = make_emergency_key()
    errors = {}
    for t in cfg.get("targets", []):
        try:
            repo = open_repo(t, create=False)
            if repo.exists():
                repo.key_add(key)
        except Exception as e:  # noqa
            errors[t["id"]] = str(e)
    _write_secret(_p("emergency.key"), key + "\n")
    return key, errors


# --------------------------------------------------------------------------
# Repositories
# --------------------------------------------------------------------------
def open_repo(t, create=True):
    """Bindet das Ziel ein und öffnet sein Repository (legt es bei Bedarf an)."""
    url = T.repo_dir(t, create=create)
    repo = R.Repo(url, passfile(), cache_dir=os.path.join(CONFIG_DIR, "cache", t["id"]))
    if create:
        fresh = repo.ensure()
        if fresh and emergency_exists():
            try:
                repo.key_add(read_emergency())
            except R.ResticError:
                pass
        repo.unlock()
    return repo


def invalidate(tid=None):
    with _cache_lock:
        if tid:
            _cache.pop(tid, None)
        else:
            _cache.clear()


def _runs_of(t):
    """-> [(ts, snaps, meta)] eines Ziels, kurz zwischengespeichert."""
    now = time.time()
    with _cache_lock:
        c = _cache.get(t["id"])
        if c and now - c[0] < CACHE_TTL:
            return c[1]
    repo = open_repo(t, create=False)
    if not repo.exists():
        res = []
    else:
        res = R.complete_runs(repo.snapshots())
    with _cache_lock:
        _cache[t["id"]] = (now, res)
    return res


def list_runs(cfg, errors=None):
    out = []
    for t in cfg.get("targets", []):
        if not t.get("enabled", True):
            continue
        try:
            runs = _runs_of(t)
        except Exception as e:  # noqa
            if errors is not None:
                errors[t["id"]] = str(e)
            continue
        for ts, snaps, meta in runs:
            items = sorted({R.tag_value(s, "item") for s in snaps if R.tag_value(s, "item")})
            size = R.tag_value(meta, "size")
            out.append({
                "name": "@%s/%s" % (t["id"], ts), "engine": "restic", "target": t["id"], "target_name": t["name"],
                "host": meta.get("hostname", ""), "ts": ts, "created": meta.get("time", "")[:19],
                "unraid_version": R.tag_value(meta, "unraid"),
                "items": [{"id": i, "bytes_stored": 0} for i in items],
                "encrypted": True, "databases": [], "size": int(size) if size and size.isdigit() else 0})
    return out


def parse_name(cfg, name):
    m = NAME_RE.match(name or "")
    if not m:
        raise ValueError("Ungültiger Backup-Name")
    t = next((x for x in cfg.get("targets", []) if x["id"] == m.group(1)), None)
    if not t:
        raise ValueError("Unbekanntes Ziel")
    return t, m.group(2)


def _run(cfg, name):
    t, ts = parse_name(cfg, name)
    repo = open_repo(t, create=False)
    snaps = [s for s in repo.snapshots() if R.run_tag(ts) in (s.get("tags") or [])]
    meta = next((s for s in snaps if "meta" in (s.get("tags") or [])), None)
    if not meta:
        raise ValueError("Backup nicht gefunden oder unvollständig")
    return t, repo, ts, snaps, meta


def load_manifest(cfg, name):
    t, repo, ts, snaps, meta = _run(cfg, name)
    m = json.loads(repo.dump(meta["id"], META_DIR + "/manifest.json"))
    m["_snapshots"] = {R.tag_value(s, "item"): s["id"] for s in snaps if R.tag_value(s, "item")}
    return m


def load_steckbrief(cfg, name):
    t, repo, ts, snaps, meta = _run(cfg, name)
    return repo.dump(meta["id"], META_DIR + "/steckbrief.html")


def delete_run(cfg, name):
    t, repo, ts, snaps, meta = _run(cfg, name)
    repo.forget_ids([s["id"] for s in snaps], prune=True)
    invalidate(t["id"])


def apply_retention(job, cfg, t, repo):
    keep = int(cfg.get("retention") or 0)
    if not keep:
        return
    ids, dropped = R.runs_to_forget(repo.snapshots(), keep_last=keep)
    if ids:
        job.say("Aufbewahrung (%s): entferne %d ältere(n) Lauf/Läufe" % (t["name"], len(dropped)))
        repo.forget_ids(ids, prune=True)


# --------------------------------------------------------------------------
# Sichern
# --------------------------------------------------------------------------
def _abs_excludes(src, excludes):
    out = []
    for e in excludes or []:
        out.append(src.rstrip("/") + "/" + e[2:] if e.startswith("./") else e)
    return out


RESTORE_TXT = """Unraid Backup – Wiederherstellung ohne dieses Programm
=====================================================
Erstellt: {created}   Server: {host}   Unraid: {version}

Dieses Verzeichnis ist ein restic-Repository (verschlüsselt, mit Versionen). Zugriff mit restic (https://restic.net):

  restic -r <Ordner>/unraid-backup-restic snapshots
  restic -r <Ordner>/unraid-backup-restic restore <snapshot-id> --target /ziel

Das Passwort ist entweder das Backup-Passwort (Datei restic.pass im Konfigurationsordner des Programms)
oder der ausgedruckte Notfallschlüssel.

Ein Lauf besteht aus mehreren Snapshots mit dem Tag run:<Zeitstempel>:
item:flash (Unraid-Stick), item:appdata, item:libvirt usw., db:<name> für Datenbank-Dumps und meta
(manifest.json, steckbrief.html, VM-XMLs; Pfad /tmp/ub-meta). Beispiel:

  restic -r <Ordner>/unraid-backup-restic snapshots --tag run:<Zeitstempel>
  restic -r <Ordner>/unraid-backup-restic restore <id-von-item:flash>:/boot --target /mnt/neuer-stick

Lizenz: Die Unraid-Lizenz ist an die GUID des Sticks gebunden (Pro.key liegt in config/).
Nie direkt auf Array-Disks schreiben (Parität!).
"""


def run_backup(job, cfg, item_ids, selection=None, target_ids=None):
    selection = selection or {}
    items = [i for i in cfg["items"] if i["id"] in item_ids]
    if not items:
        raise RuntimeError("Keine Quellen ausgewählt.")
    tlist = [t for t in cfg.get("targets", []) if t.get("enabled", True) and (not target_ids or t["id"] in target_ids)]
    if not tlist:
        raise RuntimeError("Kein Backup-Ziel eingerichtet oder ausgewählt.")
    host = engine.hostname()

    # Repositories öffnen (Freigaben einbinden, Repository anlegen)
    repos = []
    for t in tlist:
        job.step = "Verbinde mit Ziel %s" % t["name"]
        try:
            repo = open_repo(t)
        except Exception as e:  # noqa
            raise RuntimeError("Ziel „%s“ nicht verfügbar: %s" % (t["name"], e))
        repos.append((t, repo))
        # Das Repository darf nicht innerhalb einer Quelle liegen
        real = os.path.realpath(repo.url)
        for it in items:
            src = os.path.realpath(it["path"])
            if real == src or real.startswith(src.rstrip("/") + "/"):
                raise RuntimeError("Das Ziel „%s“ liegt innerhalb der Quelle „%s“ – das würde sich selbst sichern." % (t["name"], it["id"]))

    # eindeutiger Zeitstempel (in allen Repositories)
    while True:
        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        if not any(R.run_tag(ts) in (s.get("tags") or []) for _, r in repos for s in r.snapshots()):
            break
        time.sleep(1)
    run_tag = R.run_tag(ts)
    job.say("Lauf %s auf %d Ziel(en): %s" % (ts, len(repos), ", ".join(t["name"] for t, _ in repos)))

    ids = {i["id"] for i in items}
    stopped_c, stopped_v = [], []
    dbc = cfg.get("db_dumps") or {}
    db_entries = {}
    try:
        # Datenbank-Dumps zuerst (Container laufen noch)
        if dbc.get("enabled") and "appdata" in ids:
            import dbdump
            app_item = next(i for i in items if i["id"] == "appdata")
            for t, repo in repos:
                job.step = "Datenbanken sichern (%s)" % t["name"]
                db_entries[t["id"]] = dbdump.dump_to_repo(job, repo, run_tag, host, dbc, app_item["path"])
        if cfg.get("stop_containers") and ids & {"appdata", "dockerimg"}:
            job.step = "Container stoppen"
            stopped_c = engine.stop_containers(job)
        if cfg.get("stop_vms") and ids & {"domains", "libvirt"}:
            job.step = "VMs herunterfahren"
            stopped_v = engine.stop_vms(job)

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
            total = engine.SIZES.measure(it["id"], src) if members is None else \
                sum(engine.SIZES.measure(it["id"] + "/" + m, os.path.join(src, m)) for m in members)
            plan.append((it, members, total))
        if not plan:
            raise RuntimeError("Nichts gesichert – keine der Quellen existiert.")
        one = sum(p[2] for p in plan) or 1
        grand = one * len(repos)
        job.report(0, grand)
        job.say("Gesamtumfang ca. %s%s" % (engine.human(one), " je Ziel" if len(repos) > 1 else ""))
        t_start = time.time()
        base = 0
        summaries = {}

        for t, repo in repos:
            entries, warn_total = [], 0
            for it, members, total in plan:
                job.check()
                job.step = "%s → %s" % (it["label"], t["name"])
                job.say("Sichere %s%s nach %s …" % (it["id"], " (%d Ordner)" % len(members) if members is not None else "", t["name"]))
                t0 = time.time()
                res = repo.backup(job, it["path"], [run_tag, "item:" + it["id"]], host,
                                  excludes=_abs_excludes(it["path"], it.get("exclude")),
                                  on_progress=lambda d, tt, b=base, tot=total: job.report(b + min(d, tot or d), grand),
                                  only=members)
                for w in res["warnings"][:10]:
                    job.say(w, "warn")
                warn_total += len(res["warnings"])
                base += max(total, 1)
                job.report(min(base, grand), grand)
                job.say("  fertig: %s neu gespeichert (%.0fs)" % (engine.human(res["bytes_added"]), time.time() - t0))
                entry = {"id": it["id"], "label": it["label"], "source": it["path"], "exclude": it.get("exclude", []),
                         "snapshot_id": res["snapshot_id"], "bytes_raw": res["bytes_processed"], "bytes_stored": res["bytes_added"],
                         "encrypted": False,
                         "dirs": members if members is not None else engine.list_children(it["path"])}
                if members is not None:
                    entry["include"] = members
                entries.append(entry)
            summaries[t["id"]] = (entries, sum(e["bytes_raw"] for e in entries))

        # Meta-Snapshot je Ziel (zuletzt: erst damit ist der Lauf vollständig)
        job.step = "Inventar & Manifest"
        inv = engine.inventory()
        created = datetime.datetime.now().isoformat(timespec="seconds")
        xml_dir = None
        if engine.which("virsh") and inv["vms"]:
            xml_dir = {}
            for vm in inv["vms"]:
                rc, xml = engine._run(["virsh", "dumpxml", vm["name"]])
                if rc == 0:
                    xml_dir[vm["name"]] = xml
        for t, repo in repos:
            entries, raw_total = summaries[t["id"]]
            manifest = {"format": 2, "engine": "restic", "created": created, "host": host,
                        "unraid_version": engine.unraid_version(), "items": entries, "inventory": inv,
                        "databases": db_entries.get(t["id"], []), "encryption": {"scheme": "restic"}}
            mdir = META_DIR
            shutil.rmtree(mdir, ignore_errors=True)
            os.makedirs(mdir)
            try:
                with open(os.path.join(mdir, "manifest.json"), "w") as f:
                    json.dump(manifest, f, indent=2)
                try:
                    import steckbrief
                    steckbrief.generate(manifest, os.path.join(mdir, "steckbrief.html"))
                except Exception as e:  # noqa
                    job.say("Steckbrief konnte nicht erstellt werden: %s" % e, "warn")
                with open(os.path.join(mdir, "RESTORE.txt"), "w") as f:
                    f.write(RESTORE_TXT.format(created=created, host=host, version=manifest["unraid_version"] or "?"))
                if xml_dir:
                    os.makedirs(os.path.join(mdir, "vm-xml"))
                    for n, x in xml_dir.items():
                        with open(os.path.join(mdir, "vm-xml", n + ".xml"), "w") as f:
                            f.write(x)
                tags = [run_tag, "meta", "size:%d" % raw_total]
                if manifest["unraid_version"] and re.match(r"^[A-Za-z0-9._-]+$", manifest["unraid_version"]):
                    tags.append("unraid:" + manifest["unraid_version"])
                repo.backup(job, mdir, tags, host)
            finally:
                shutil.rmtree(mdir, ignore_errors=True)
            apply_retention(job, cfg, t, repo)
            invalidate(t["id"])
        dur = max(time.time() - t_start, 1)
        first = summaries[repos[0][0]["id"]][0]
        job.result = {"name": "@%s/%s" % (repos[0][0]["id"], ts),
                      "bytes": sum(e["bytes_stored"] for e in first),
                      "avg_speed": sum(e["bytes_raw"] for e in first) * len(repos) / dur}
        job.say("Backup abgeschlossen: %s neu gespeichert (%s gelesen)" % (
            engine.human(job.result["bytes"]), engine.human(sum(e["bytes_raw"] for e in first))))
    finally:
        if stopped_v:
            engine.start_vms(job, stopped_v)
        if stopped_c:
            engine.start_containers(job, stopped_c)


# --------------------------------------------------------------------------
# Wiederherstellen, prüfen
# --------------------------------------------------------------------------
def run_restore(job, cfg, name, selections):
    t, repo, ts, snaps, meta = _run(cfg, name)
    manifest = json.loads(repo.dump(meta["id"], META_DIR + "/manifest.json"))
    by_id = {i["id"]: i for i in manifest["items"]}
    if not selections:
        raise RuntimeError("Nichts ausgewählt.")
    grand = sum(by_id.get(x["id"], {}).get("bytes_raw", 0) for x in selections) or 1
    base = 0
    job.report(0, grand)
    for sel in selections:
        job.check()
        it = by_id.get(sel["id"])
        if not it:
            raise RuntimeError("Unbekanntes Element: %s" % sel["id"])
        target = sel.get("target") or it["source"]
        if not os.path.isabs(target):
            raise RuntimeError("Zielpfad muss absolut sein: %s" % target)
        only = [m[2:] if m.startswith("./") else m for m in sel.get("only", []) if m.strip()]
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
                cur = os.path.join(target, m)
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
        sid = it.get("snapshot_id")
        if not sid:
            raise RuntimeError("Snapshot für %s fehlt im Manifest" % it["id"])
        repo.restore(job, sid, target, subpath=it["source"].rstrip("/") or "/",
                     include=["/" + m for m in only],
                     on_progress=lambda d, tt, b=base: job.report(b + d, grand))
        base += it.get("bytes_raw", 0)
        job.say("  fertig: %s" % it["id"])
    job.progress = 100
    job.say("Wiederherstellung abgeschlossen. Siehe Anleitung für die nächsten Schritte.")


def run_restore_db(job, cfg, name, file, target=None):
    import dbdump
    t, repo, ts, snaps, meta = _run(cfg, name)
    manifest = json.loads(repo.dump(meta["id"], META_DIR + "/manifest.json"))
    entry = next((d for d in manifest.get("databases", []) if d.get("file") == file and d.get("ok")), None)
    if not entry:
        raise RuntimeError("Dump nicht gefunden.")
    job.step = "Stelle Datenbank wieder her: %s" % (entry.get("container") or entry.get("source"))
    job.say("Spiele %s ein …" % entry["file"])
    dbdump.restore_from_repo(job, repo, entry, target)
    job.progress = 100
    job.say("Datenbank wiederhergestellt.")


def run_verify(job, cfg, name):
    t, repo, ts, snaps, meta = _run(cfg, name)
    job.step = "Prüfe Repository %s" % t["name"]
    job.say("Prüfe die Struktur und eine Stichprobe (10 %%) der gespeicherten Daten in %s …" % t["name"])
    repo.check(read_data_subset="10%")
    job.say("Repository ist in Ordnung.")
