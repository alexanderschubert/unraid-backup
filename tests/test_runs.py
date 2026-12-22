"""End-to-End-Test der restic-Läufe mit gefälschtem Unraid-Baum:  python3 tests/test_runs.py (braucht restic)"""
import json, os, shutil, subprocess, sys, tempfile, time
root = tempfile.mkdtemp(prefix="ubruns-")
boot, appdata, system, cfgdir = [os.path.join(root, d) for d in ("boot", "appdata", "system", "cfg")]
os.environ.update(UB_BOOT=boot, UB_APPDATA=appdata, UB_SYSTEM=system, UB_DOMAINS=os.path.join(root, "domains"),
                  UB_DEST=os.path.join(root, "dest"), UB_CONFIG_DIR=cfgdir, UB_MOUNT_ROOT=os.path.join(root, "mnt"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, resticeng as R
if not R.binary():
    print("(restic nicht installiert – Tests übersprungen)"); sys.exit(0)
import runs, targets as T

def w(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(d)
w(boot + "/config/ident.cfg", 'NAME="Tower"\n'); w(boot + "/config/Pro.key", "KEY"); w(boot + "/config/plugins/foo.plg", "<plg/>")
w(boot + "/extra/x.txt", "x"); w(boot + "/bzimage", "x" * 1000); w(boot + "/changes.txt", "# Version 7.0.1 2025-01-01\n")
w(appdata + "/plex/db.txt", "PLEX" * 1000); w(appdata + "/nextcloud/cfg.php", "NC"); w(appdata + "/plex/cache/c.bin", "c" * 100)
w(system + "/libvirt/libvirt.img", "IMG")
fake = os.path.join(root, "fakebin"); os.makedirs(fake); state = os.path.join(root, "dbstate"); os.makedirs(state)
open(fake + "/docker", "w").write("""#!/bin/sh
if [ "$1" = "ps" ]; then printf 'pg1\\tpostgres:16\\nweb\\tnginx\\n'; exit 0; fi
if [ "$1" = "exec" ]; then shift; [ "$1" = "-i" ] && { shift; cat > "%s/restored-$1"; exit 0; }
  echo "-- PostgreSQL dump"; echo "CREATE TABLE t; -- pg1 daten"; exit 0; fi
exit 0
""" % state); os.chmod(fake + "/docker", 0o755)
os.environ["PATH"] = fake + ":" + os.environ["PATH"]
runs.configure(cfgdir)

mgr = engine.JobManager()
def run(fn):
    j = mgr.start("t", "t", fn)
    while j.state == "running": time.sleep(0.05)
    return j

cfg = engine.default_config()
cfg["stop_containers"] = False; cfg["retention"] = 3; cfg["db_dumps"] = {"enabled": True, "sqlite": False, "skip": []}
cfg["items"] = [dict(i, exclude=(["./bz*", "./previous"] if i["id"] == "flash" else ["./plex/cache"] if i["id"] == "appdata" else [])) for i in cfg["items"]]
t1 = {"id": "lokal", "name": "Lokal", "kind": "folder", "enabled": True, "path": os.path.join(root, "ziel1")}
t2 = {"id": "zweit", "name": "Zweit", "kind": "folder", "enabled": True, "path": os.path.join(root, "ziel2")}
cfg["targets"] = [t1]

# kein Ziel -> Fehler; Ziel innerhalb der Quelle -> Fehler
j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[]), ["flash"])); assert j.state == "error" and "Ziel" in j.error
bad = dict(cfg, targets=[{"id": "x", "name": "X", "kind": "folder", "enabled": True, "path": appdata + "/backups"}])
j = run(lambda j: runs.run_backup(j, bad, ["appdata"])); assert j.state == "error" and "innerhalb" in j.error, j.error

# erster Lauf, ein Ziel; Passwort entsteht von selbst
j = run(lambda j: runs.run_backup(j, cfg, ["flash", "appdata", "libvirt"]))
for l in j.log: print(l["msg"])
assert j.state == "done", j.error
assert runs.has_passfile() and oct(os.stat(cfgdir + "/restic.pass").st_mode & 0o777) == "0o600"
lst = runs.list_runs(cfg)
assert len(lst) == 1 and lst[0]["target"] == "lokal" and lst[0]["name"].startswith("@lokal/"), lst
assert sorted(i["id"] for i in lst[0]["items"]) == ["appdata", "flash", "libvirt"] and lst[0]["size"] > 4000 and lst[0]["unraid_version"] == "7.0.1", lst
name = lst[0]["name"]
m = runs.load_manifest(cfg, name)
assert m["engine"] == "restic" and {i["id"] for i in m["items"]} == {"flash", "appdata", "libvirt"}
assert m["databases"][0]["ok"] and m["databases"][0]["container"] == "pg1", m["databases"]
assert "plex" in [i for i in m["items"] if i["id"] == "appdata"][0]["dirs"]
assert "Tower" in runs.load_steckbrief(cfg, name).decode() or b"Steckbrief" in runs.load_steckbrief(cfg, name)

# Wiederherstellen: Flash nur config, Appdata nur plex (ohne Ausschluss), vorhandenes wird umbenannt
newboot = os.path.join(root, "newboot"); w(newboot + "/config/alt.cfg", "alt")
newapp = os.path.join(root, "newapp"); w(newapp + "/plex/alt.txt", "alt")
sel = [{"id": "flash", "target": newboot, "only": ["./config", "./extra"]}, {"id": "appdata", "target": newapp, "only": ["./plex"]}]
j = run(lambda j: runs.run_restore(j, cfg, name, sel)); assert j.state == "done", j.error
assert open(newboot + "/config/Pro.key").read() == "KEY" and os.path.exists(newboot + "/extra/x.txt") and not os.path.exists(newboot + "/bzimage")
assert [d for d in os.listdir(newboot) if d.startswith("config.pre-restore-")]
assert open(newapp + "/plex/db.txt").read() == "PLEX" * 1000 and not os.path.exists(newapp + "/plex/cache") and not os.path.exists(newapp + "/nextcloud")
assert [d for d in os.listdir(newapp) if d.startswith("plex.pre-restore-")]
# alles aus appdata
full = os.path.join(root, "full")
j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": full, "only": []}])); assert j.state == "done", j.error
assert os.path.exists(full + "/nextcloud/cfg.php")
# Dateiansicht
b0 = runs.browse(cfg, name, "appdata", "")
assert [e["name"] for e in b0["entries"]][:1] == ["nextcloud"] or {e["name"] for e in b0["entries"]} >= {"plex", "nextcloud"}, b0
assert all(e["type"] == "dir" for e in b0["entries"])
b1 = runs.browse(cfg, name, "appdata", "plex")
assert {e["name"]: e["type"] for e in b1["entries"]}.get("db.txt") == "file"
for bad in ("../x", "plex/../.."):
    try: runs.browse(cfg, name, "appdata", bad); raise SystemExit("Pfad mit .. akzeptiert")
    except ValueError: pass
try: runs.browse(cfg, name, "gibtsnicht", ""); raise SystemExit("unbekanntes Element")
except ValueError: pass
# einzelne Datei, Konfliktbehandlung
one = os.path.join(root, "one"); w(one + "/plex/db.txt", "ALT"); w(one + "/plex/andere.txt", "bleibt")
_v = subprocess.run([R.binary(), "version"], capture_output=True, text=True).stdout.split()
NEW_RESTIC = tuple(int(x) for x in _v[1].split(".")[:2]) >= (0, 17)           # --overwrite gibt es erst ab 0.17 (das Image bringt 0.20)
if NEW_RESTIC:
    j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": one, "only": ["./plex/db.txt"], "conflict": "skip"}])); assert j.state == "done", j.error
    assert open(one + "/plex/db.txt").read() == "ALT"                               # übersprungen
j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": one, "only": ["./plex/db.txt"], "conflict": "overwrite"}])); assert j.state == "done", j.error
assert open(one + "/plex/db.txt").read() == "PLEX" * 1000 and open(one + "/plex/andere.txt").read() == "bleibt"
w(one + "/plex/db.txt", "ALT2")
j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": one, "only": ["./plex/db.txt"]}])); assert j.state == "done", j.error   # Standard: umbenennen
assert open(one + "/plex/db.txt").read() == "PLEX" * 1000 and [f for f in os.listdir(one + "/plex") if f.startswith("db.txt.pre-restore-")]
# alles + umbenennen: oberste Einträge werden beiseite gelegt
w(one + "/nextcloud/cfg.php", "ALT")
j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": one, "only": []}])); assert j.state == "done", j.error
assert open(one + "/nextcloud/cfg.php").read() == "NC" and [d for d in os.listdir(one) if d.startswith("nextcloud.pre-restore-")]
j = run(lambda j: runs.run_restore(j, cfg, name, [{"id": "appdata", "target": one, "only": [], "conflict": "quatsch"}])); assert j.state == "error"
# letzte Sicherung je Quelle
lb = runs.last_backups(cfg)
assert lb["full"]["appdata"]["target"] == "Lokal" and lb["full"]["flash"]["time"][:4].isdigit() and not lb["dirs"], lb

# Fehler: relativer Pfad, unbekanntes Element, Pfad mit ..
for s_ in ([{"id": "flash", "target": "relativ"}], [{"id": "gibtsnicht", "target": "/x"}], [{"id": "appdata", "target": full, "only": ["../x"]}]):
    j = run(lambda j: runs.run_restore(j, cfg, name, s_)); assert j.state == "error", s_
# Datenbank
j = run(lambda j: runs.run_restore_db(j, cfg, name, "/db/pg1.postgres.sql")); assert j.state == "done", j.error
assert "pg1 daten" in open(state + "/restored-pg1").read()
j = run(lambda j: runs.run_restore_db(j, cfg, name, "/db/gibtsnicht.sql")); assert j.state == "error"
# Prüfen
j = run(lambda j: runs.run_verify(j, cfg, name)); assert j.state == "done", j.error
# Restore-Test: bestehender Lauf, Stichproben, Dump
cfg["restore_test"] = {"enabled": True, "time": "05:00", "days": [6], "sample": 5, "which": "latest", "read_percent": 100}
runs.invalidate()
j = run(lambda j: runs.run_restore_test(j, cfg, name)); assert j.state == "done", j.error
assert j.result["archives"] == 3 and j.result["dumps"] == 1 and j.result["files_sampled"] >= 3 and not j.result["problems"], j.result
# ohne Namen: neuestes Backup
j = run(lambda j: runs.run_restore_test(j, cfg)); assert j.state == "done", j.error
# Namen werden streng geprüft
for bad_name in ("../etc", "@lokal/../x", "Tower/2026-01-01_000000", "@unbekannt/2026-01-01_000000"):
    try: runs.parse_name(cfg, bad_name); raise SystemExit("Name akzeptiert: %r" % bad_name)
    except ValueError: pass

# Notfallschlüssel: erzeugen, zweites Ziel bekommt ihn automatisch, öffnet beide Repositories
key, errs = runs.create_emergency(cfg)
assert len(key) == 35 and not errs and runs.emergency_exists()
try: runs.create_emergency(cfg); raise SystemExit("zweiter Schlüssel ohne rotate")
except RuntimeError: pass
cfg["targets"] = [t1, t2]
time.sleep(1.1)
j = run(lambda j: runs.run_backup(j, cfg, ["flash"], target_ids=["lokal", "zweit"])); assert j.state == "done", j.error
runs.invalidate()
lst = runs.list_runs(cfg)
assert sorted(r["target"] for r in lst) == ["lokal", "lokal", "zweit"], [(r["target"], r["ts"]) for r in lst]
em = os.path.join(root, "em"); open(em, "w").write(key)
for t in (t1, t2):
    r = R.Repo(T.repo_dir(t), em, cache_dir=os.path.join(root, "c-" + t["id"]))
    assert r.key_count() == 2 and r.snapshots(), t["id"]
# nur ein Ziel gewählt
time.sleep(1.1)
j = run(lambda j: runs.run_backup(j, cfg, ["flash"], target_ids=["zweit"])); assert j.state == "done"
runs.invalidate(); assert len([r for r in runs.list_runs(cfg) if r["target"] == "zweit"]) == 2

# Aufbewahrung (3) und Löschen
for _ in range(4):
    time.sleep(1.1)
    j = run(lambda j: runs.run_backup(j, cfg, ["flash"], target_ids=["lokal"])); assert j.state == "done", j.error
runs.invalidate()
mine = [r for r in runs.list_runs(cfg) if r["target"] == "lokal"]
assert len(mine) == 3, [r["ts"] for r in mine]
j = run(lambda j: None)
runs.delete_run(cfg, mine[0]["name"]); runs.invalidate()
assert len([r for r in runs.list_runs(cfg) if r["target"] == "lokal"]) == 2

# Auswahl einzelner Ordner beim Sichern
j = run(lambda j: runs.run_backup(j, cfg, ["appdata"], {"appdata": ["nextcloud"]}, ["zweit"])); assert j.state == "done", j.error
runs.invalidate(); lb = runs.last_backups(cfg)
assert lb["dirs"]["appdata/nextcloud"]["target"] == t2["name"] and "appdata/plex" not in lb["dirs"], lb
runs.invalidate()
newest = [r for r in runs.list_runs(cfg) if r["target"] == "zweit"][0]["name"]
m = runs.load_manifest(cfg, newest)
assert m["items"][0]["include"] == ["nextcloud"]
out = os.path.join(root, "teil")
j = run(lambda j: runs.run_restore(j, cfg, newest, [{"id": "appdata", "target": out, "only": []}])); assert j.state == "done", j.error
assert os.path.exists(out + "/nextcloud/cfg.php") and not os.path.exists(out + "/plex")
# Ziel nicht erreichbar -> verständlicher Fehler
j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[{"id": "weg", "name": "Weg", "kind": "smb", "enabled": True, "host": "127.0.0.1", "share": "x", "subpath": "", "user": "", "password": "", "smb_version": ""}]), ["flash"]))
assert j.state == "error" and "Weg" in j.error, j.error

# beschädigtes Repository wird vom Restore-Test erkannt
t3 = {"id": "kaputt", "name": "Kaputt", "kind": "folder", "enabled": True, "path": os.path.join(root, "ziel3")}
cfg3 = dict(cfg, targets=[t3])
j = run(lambda j: runs.run_backup(j, cfg3, ["flash"])); assert j.state == "done", j.error
runs.invalidate(); n3 = runs.list_runs(cfg3)[0]["name"]
data_dir = T.repo_dir(t3) + "/data"
victim = [os.path.join(dp, f) for dp, _, fs in os.walk(data_dir) for f in fs][0]
blob = bytearray(open(victim, "rb").read()); blob[len(blob) // 2] ^= 0xFF; open(victim, "wb").write(blob)   # ein Byte kippt
cfg3["restore_test"] = {"sample": 3, "read_percent": 100, "which": "latest"}
j = run(lambda j: runs.run_restore_test(j, cfg3, n3))
assert j.state == "error" and "fehlgeschlagen" in j.error, (j.state, j.error)
assert any("Repository" in p_ for p_ in j.result["problems"]), j.result
j = run(lambda j: runs.run_restore_test(j, dict(cfg, targets=[])))
assert j.state == "error" and "kein Backup" in j.error, j.error

# Repository mit fremdem Passwort (z. B. von einer früheren Installation): ohne Passwort Fehler, mit eigenem Passwort lesbar
t4 = {"id": "fremd", "name": "Fremd", "kind": "folder", "enabled": True, "path": os.path.join(root, "ziel4")}
os.makedirs(T.repo_dir(t4, create=True)); open(root + "/fremdpw", "w").write("altes-passwort\n")
R.Repo(T.repo_dir(t4), root + "/fremdpw", cache_dir=os.path.join(root, "c4")).init()
try: runs.open_repo(t4, create=False).exists(); raise SystemExit("fremdes Repository ohne Passwort geöffnet")
except R.ResticError as e: assert e.kind == "password"
t4p = T.sanitize(dict(t4, repo_password="altes-passwort"))
assert t4p["repo_password"] == "altes-passwort" and "repo_password" not in T.public(t4p) and T.public(t4p)["has_repo_password"]
assert T.sanitize(dict(t4, repo_password=""), t4p)["repo_password"] == "altes-passwort"
assert runs.open_repo(t4p, create=False).exists()
assert oct(os.stat(cfgdir + "/pw/fremd").st_mode & 0o777) == "0o600"
j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[t4p]), ["flash"])); assert j.state == "done", j.error     # Backup in das fremde Repository
# Plan-Tag und Aufbewahrung je Plan: häufige Läufe verdrängen seltene nicht
t5 = {"id": "plan", "name": "Plan", "kind": "folder", "enabled": True, "path": os.path.join(root, "ziel5")}
cfg5 = dict(cfg, targets=[t5], retention=2)
for pl in ("woche", "woche", "stuendlich", "woche", "stuendlich", "stuendlich", "stuendlich"):
    time.sleep(1.1)
    j = run(lambda j: runs.run_backup(j, cfg5, ["flash"], None, None, pl)); assert j.state == "done", j.error
runs.invalidate()
by = {}
for r in runs.list_runs(cfg5): by.setdefault(r["plan"], []).append(r["ts"])
assert {k: len(v) for k, v in by.items()} == {"woche": 2, "stuendlich": 2}, by
shutil.rmtree(root)
print("RUNS-TESTS OK")
