"""Backup-Läufe mit restic: sichern, auflisten, wiederherstellen, prüfen, löschen (über alle Ziele)."""
import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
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


def passfile_for(t):
    """Passwortdatei für ein Ziel: eigenes Passwort (Repository stammt von woanders), sonst das Backup-Passwort."""
    rp = t.get("repo_password")
    if not rp:
        return passfile()
    path = _p(os.path.join("pw", t["id"]))
    _write_secret(path, rp + "\n")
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
    url, env = T.repo_spec(t, CONFIG_DIR, create=create)
    repo = R.Repo(url, passfile_for(t), env=env, cache_dir=os.path.join(CONFIG_DIR, "cache", t["id"]))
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
                "host": meta.get("hostname", ""), "ts": ts, "created": engine.iso_local(meta.get("time", "")),
                "unraid_version": R.tag_value(meta, "unraid"), "plan": R.plan_of(meta),
                "items": [{"id": i, "bytes_stored": 0} for i in items],
                "encrypted": True, "databases": [], "size": int(size) if size and size.isdigit() else 0})
    return out


def last_backups(cfg, errors=None):
    """Wann wurde welche Quelle zuletzt gesichert? Abgeleitet aus den Pfaden der Snapshots.
    -> {"full": {item_id: {time,target}}, "dirs": {"item_id/ordner": {time,target}}}  (full = ganze Quelle)"""
    paths = {i["id"]: i["path"].rstrip("/") or "/" for i in cfg.get("items", [])}
    out = {"full": {}, "dirs": {}}

    def put(kind, key, t, name):
        if t > out[kind].get(key, {}).get("time", ""):
            out[kind][key] = {"time": t, "target": name}

    for tg in cfg.get("targets", []):
        if not tg.get("enabled", True):
            continue
        try:
            found = _runs_of(tg)
        except Exception as e:  # noqa
            if errors is not None:
                errors[tg["id"]] = str(e)
            continue
        for _, snaps, _meta in found:
            for snap in snaps:
                iid = R.tag_value(snap, "item")
                if iid not in paths:
                    continue
                when = engine.iso_local(snap.get("time", ""))
                for pth in snap.get("paths") or []:
                    if (pth.rstrip("/") or "/") == paths[iid]:
                        put("full", iid, when, tg["name"])
                    elif os.path.dirname(pth) == paths[iid]:
                        put("dirs", iid + "/" + os.path.basename(pth), when, tg["name"])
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


RESTORE_TXT = """Unraid Backup Manager – Wiederherstellung ohne dieses Programm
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


def run_backup(job, cfg, item_ids, selection=None, target_ids=None, plan="manual"):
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
        real = os.path.realpath(repo.url) if t["kind"] in T.LOCAL else None
        for it in items if real else []:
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
    # Nur was wirklich betroffen ist: Container/VMs, deren Ordner in diesem Lauf gesichert werden
    cont_names, dump_names, sqlite_dirs, vm_names = set(), None, None, set()
    if "appdata" in ids:
        app_item = next(i for i in items if i["id"] == "appdata")
        members = selection.get("appdata")
        cont_names = engine.affected_by(engine.containers_catalog(app_item["path"]), members)
        if members is not None:
            dump_names = cont_names
            sqlite_dirs = [os.path.join(app_item["path"], m) for m in members]
    if "dockerimg" in ids:
        cont_names = None                       # das Docker-Image gehört allen
    if "libvirt" in ids:
        vm_names = None
    elif "domains" in ids:
        dom = next(i for i in items if i["id"] == "domains")
        vm_names = engine.affected_by(engine.vms_catalog(dom["path"]), selection.get("domains"))
    try:
        # Datenbank-Dumps zuerst (Container laufen noch)
        if dbc.get("enabled") and "appdata" in ids:
            import dbdump
            app_item = next(i for i in items if i["id"] == "appdata")
            for t, repo in repos:
                job.step = "Datenbanken sichern (%s)" % t["name"]
                db_entries[t["id"]] = dbdump.dump_to_repo(job, repo, run_tag, host, dbc, app_item["path"],
                                                       only=dump_names, sqlite_dirs=sqlite_dirs)
        if cfg.get("stop_containers") and ids & {"appdata", "dockerimg"}:
            job.step = "Container stoppen"
            engine.stop_containers(job, stopped_c, cont_names)
        if cfg.get("stop_vms") and ids & {"domains", "libvirt"}:
            job.step = "VMs herunterfahren"
            engine.stop_vms(job, stopped_v, vm_names)

        todo = []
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
            todo.append((it, members, total))
        if not todo:
            raise RuntimeError("Nichts gesichert – keine der Quellen existiert.")
        one = sum(p[2] for p in todo) or 1
        grand = one * len(repos)
        job.report(0, grand)
        job.say("Gesamtumfang ca. %s%s" % (engine.human(one), " je Ziel" if len(repos) > 1 else ""))
        t_start = time.time()
        base = 0
        summaries = {}

        for t, repo in repos:
            entries, warn_total = [], 0
            for it, members, total in todo:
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
        created = engine.iso_local()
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
                if re.match(r"^[a-z0-9][a-z0-9_-]{0,23}$", plan or ""):
                    tags.append("plan:" + plan)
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
        # Für die Benachrichtigung: was dieser Lauf gesichert hat (ein Auftrag kann aus mehreren Läufen bestehen)
        try:
            done = contents(items, selection)
        except Exception as e:  # noqa
            job.say("Inhaltsübersicht nicht möglich: %s" % e, "warn")
            done = {}
        done.update(bytes=job.result["bytes"], targets=[t["name"] for t, _ in repos],
                    dumps=[d.get("container") or d.get("source") or "?" for d in db_entries.get(repos[0][0]["id"], []) if d.get("ok")])
        job.contents = getattr(job, "contents", []) + [done]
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
def contents(items, selection):
    """Namen der gesicherten Container, VMs, sonstigen Ordner und übrigen Quellen."""
    out = {"containers": [], "vms": [], "folders": [], "system": []}
    for it in items:
        cat = engine.containers_catalog(it["path"]) if it["id"] == "appdata" else engine.vms_catalog(it["path"]) if it["id"] == "domains" else None
        if cat is None:
            out["system"].append(it["label"].split(" (")[0] if it.get("builtin") else it["label"])
            continue
        members = selection.get(it["id"])
        members = set(engine.list_children(it["path"]) if members is None else members)
        out["containers" if it["id"] == "appdata" else "vms"] += [c["name"] for c in cat if members & set(c["dirs"])]
        out["folders"] += sorted(members - {d for c in cat for d in c["dirs"]})
    return out


def contents_text(done):
    """Mehrere Läufe eines Auftrags -> Zeilen für die Benachrichtigung."""
    def merged(key):
        seen = []
        for d in done:
            seen += [x for x in d.get(key, []) if x not in seen]
        return seen
    lines = []
    for key, title in (("containers", "Container"), ("vms", "VMs"), ("system", "System"), ("folders", "Weitere Ordner"), ("dumps", "Datenbank-Dumps"), ("targets", "Ziele")):
        names = merged(key)
        if names:
            more = " und %d weitere" % (len(names) - 30) if len(names) > 30 else ""
            lines.append("%s%s: %s%s" % (title, "" if key in ("system", "targets") else " (%d)" % len(names), ", ".join(names[:30]), more))
    return lines


CONFLICT_MODES = ("rename", "overwrite", "changed", "skip")
OVERWRITE = {"rename": "always", "overwrite": "always", "changed": "if-changed", "skip": "never"}


def _glob_escape(p):
    return re.sub(r"([*?\[\\])", r"\\\1", p)


def browse(cfg, name, item_id, sub=""):
    """Direkte Kinder eines Ordners im Backup eines Elements -> [{name,type,size}], Ordner zuerst."""
    sub = (sub or "").strip("/")
    if ".." in sub.split("/") or "\0" in sub:
        raise ValueError("Ungültiger Pfad")
    t, repo, ts, snaps, meta = _run(cfg, name)
    manifest = json.loads(repo.dump(meta["id"], META_DIR + "/manifest.json"))
    it = next((i for i in manifest["items"] if i["id"] == item_id), None)
    if not it or not it.get("snapshot_id"):
        raise ValueError("Element nicht im Backup")
    base = it["source"].rstrip("/")
    ents = repo.ls(it["snapshot_id"], (base + "/" + sub) if sub else (base or "/"))
    ents.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    return {"item": item_id, "source": it["source"], "path": sub, "entries": ents}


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
        mode = sel.get("conflict") or ("rename" if sel.get("rename_existing", True) else "overwrite")
        if mode not in CONFLICT_MODES:
            raise RuntimeError("Unbekannte Konfliktbehandlung: %s" % mode)
        sid = it.get("snapshot_id")
        if not sid:
            raise RuntimeError("Snapshot für %s fehlt im Manifest" % it["id"])
        if mode == "rename" and not flash:
            names = only
            if not names:                                   # alles: die obersten Einträge des Backups
                names = [e["name"] for e in repo.ls(sid, it["source"].rstrip("/") or "/")]
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            for m in names:
                cur = os.path.join(target, m)
                if os.path.lexists(cur) and not (os.path.islink(cur) and os.path.isdir(cur)):
                    keep = "%s.pre-restore-%s" % (cur, stamp)
                    os.rename(cur, keep)
                    job.say("Vorhandenes %s gesichert als %s" % (m, os.path.basename(keep)))
        if flash:
            cfgdir = os.path.join(target, "config")
            if os.path.isdir(cfgdir) and os.listdir(cfgdir):
                bak = cfgdir + ".pre-restore-" + datetime.datetime.now().strftime("%H%M%S")
                job.say("Bestehende config wird gesichert nach %s" % bak)
                shutil.copytree(cfgdir, bak)
        repo.restore(job, sid, target, subpath=it["source"].rstrip("/") or "/",
                     include=["/" + _glob_escape(m) for m in only], overwrite=OVERWRITE[mode],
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


def run_restore_test(job, cfg, name=None):
    """Prüft ein restic-Backup wirklich: Repository-Struktur und Stichprobe der Daten (restic check), zufällige Dateien
    je Quelle werden in ein RAM-Verzeichnis zurückgeholt und auf Größe geprüft, Datenbank-Dumps werden gelesen."""
    import random
    rt = cfg.get("restore_test") or {}
    sample_n = max(1, min(100, int(rt.get("sample", 10) or 10)))
    pct = max(0, min(100, int(rt.get("read_percent", 5) if rt.get("read_percent") is not None else 5)))
    if not name:
        lst = list_runs(cfg)
        if not lst:
            raise RuntimeError("Es gibt noch kein Backup zum Testen.")
        name = (random.choice(lst) if rt.get("which") == "random" and len(lst) > 1 else lst[0])["name"]
    t, repo, ts, snaps, meta = _run(cfg, name)
    manifest = json.loads(repo.dump(meta["id"], META_DIR + "/manifest.json"))
    items = [i for i in manifest["items"] if i.get("snapshot_id")]
    dbs = [d for d in manifest.get("databases", []) if d.get("ok")]
    job.say("Teste Backup %s auf %s (%d Quellen, %d Datenbank-Dumps)" % (name, t["name"], len(items), len(dbs)))
    summary = {"backup": name, "archives": 0, "dumps": 0, "checksum_only": 0, "files_sampled": 0, "entries": 0, "problems": []}
    problems = summary["problems"]
    steps = 1 + len(items) + len(dbs)
    done = 0

    def tick():
        nonlocal done
        done += 1
        job.report(done, steps)
    job.report(0, steps)

    job.step = "Prüfe Repository-Struktur und %d %% der Daten" % pct
    try:
        repo.check(read_data_subset=("%d%%" % pct) if pct else None)
        job.say("Repository-Struktur und %s der gespeicherten Daten sind in Ordnung." % (("%d %%" % pct) if pct else "keine"))
    except R.ResticError as e:
        problems.append("Repository: %s" % e)
        job.say("Repository: FEHLER – %s" % e, "error")
    tick()

    ram = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
    for it in items:
        job.check()
        job.step = "Teste %s" % it["id"]
        tmp = tempfile.mkdtemp(prefix="ubtest-", dir=ram)
        try:
            sample, entries = repo.sample_files(job, it["snapshot_id"], sample_n)
            summary["entries"] += entries
            if entries == 0:
                raise RuntimeError("Snapshot ist leer")
            if sample:
                repo.restore(job, it["snapshot_id"], tmp, include=[p for p, _ in sample])
                for path, size in sample:
                    f = os.path.join(tmp, path.lstrip("/"))
                    if not os.path.isfile(f):
                        raise RuntimeError("Stichprobe fehlt nach dem Wiederherstellen: %s" % path)
                    if os.path.getsize(f) != size:
                        raise RuntimeError("Stichprobe hat falsche Größe (%d statt %d Bytes): %s" % (os.path.getsize(f), size, path))
            summary["archives"] += 1
            summary["files_sampled"] += len(sample)
            job.say("%s: OK – %d Dateien im Snapshot, %d Stichproben zurückgeholt" % (it["id"], entries, len(sample)))
        except engine.Cancelled:
            raise
        except Exception as ex:  # noqa
            problems.append("%s: %s" % (it["id"], ex))
            job.say("%s: FEHLER – %s" % (it["id"], ex), "error")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        tick()

    for d in dbs:
        job.check()
        job.step = "Teste Dump %s" % (d.get("container") or os.path.basename(d.get("source", "")))
        label = d.get("container") or os.path.basename(d.get("source", ""))
        tmpf = None
        try:
            dump = repo.dump_stream(job, d["snapshot_id"], d["file"])
            head, size = b"", 0
            sink = None
            if d.get("kind") == "sqlite":
                fd, tmpf = tempfile.mkstemp(prefix="ubtest-", suffix=".db", dir=ram)
                sink = os.fdopen(fd, "wb")
            for chunk in iter(lambda: dump.stdout.read(1 << 20), b""):
                job.check()
                if len(head) < 4096:
                    head += chunk[:4096 - len(head)]
                size += len(chunk)
                if sink:
                    sink.write(chunk)
            if sink:
                sink.close()
            dump.stdout.close()
            dump.wait()
            if dump.returncode != 0:
                raise RuntimeError("restic dump endete mit Code %s" % dump.returncode)
            if size == 0:
                raise RuntimeError("Dump ist leer")
            if d.get("kind") == "sqlite":
                if not head.startswith(b"SQLite format 3\x00"):
                    raise RuntimeError("keine SQLite-Datenbank")
                if engine.which("sqlite3"):
                    r = subprocess.run(["sqlite3", tmpf, "PRAGMA integrity_check"], capture_output=True, text=True, timeout=1800)
                    if r.stdout.strip() != "ok":
                        raise RuntimeError("SQLite-Prüfung: %s" % (r.stdout.strip() or r.stderr.strip())[:200])
            elif b"dump" not in head.lower():
                raise RuntimeError("sieht nicht wie ein SQL-Dump aus")
            summary["dumps"] += 1
            job.say("%s: OK – Dump lesbar (%s)" % (label, engine.human(size)))
        except engine.Cancelled:
            raise
        except Exception as ex:  # noqa
            problems.append("%s: %s" % (label, ex))
            job.say("%s: FEHLER – %s" % (label, ex), "error")
        finally:
            if tmpf:
                try:
                    os.unlink(tmpf)
                except OSError:
                    pass
        tick()
    for d in manifest.get("databases", []):
        if not d.get("ok"):
            job.say("Hinweis: Beim Backup schlug der Dump von %s fehl: %s" % (d.get("container") or d.get("source"), d.get("error")), "warn")
    job.result = summary
    if problems:
        raise RuntimeError("Restore-Test fehlgeschlagen: %s" % "; ".join(problems[:3]) + (" …" if len(problems) > 3 else ""))
    job.say("Restore-Test bestanden.")
