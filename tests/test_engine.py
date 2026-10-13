"""End-to-End-Test mit gefälschtem Unraid-Verzeichnisbaum:  python3 tests/test_engine.py"""
import os, sys, tempfile, time, json, shutil

root = tempfile.mkdtemp(prefix="ubtest-")
boot, appdata, system, dest, newboot = [os.path.join(root, d) for d in ("boot", "appdata", "system", "dest", "newboot")]
os.environ.update(UB_BOOT=boot, UB_APPDATA=appdata, UB_SYSTEM=system, UB_DOMAINS=os.path.join(root, "domains"), UB_DEST=dest)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine  # noqa

def w(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(data)

w(boot + "/config/ident.cfg", 'NAME="Tower"\n')
w(boot + "/config/plugins/foo.plg", "<plg/>")
w(boot + "/config/plugins/dockerMan/templates-user/my-plex.xml", "<Container/>")
w(boot + "/config/Pro.key", "KEY")
w(boot + "/bzimage", "x" * 1000)
w(boot + "/changes.txt", "# Version 7.0.1 2025-01-01\n")
w(appdata + "/plex/db.sqlite", "DATA" * 1000)
w(system + "/libvirt/libvirt.img", "IMG")

cfg = engine.default_config()
cfg["compression"] = "gzip"
mgr = engine.JobManager()
ids = ["flash", "appdata", "libvirt"]
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg, ids))
while job.state == "running": time.sleep(0.1)
for l in job.log: print(l["msg"])
assert job.state == "done", job.error

bs = engine.list_backups(cfg)
assert len(bs) == 1 and bs[0]["host"] == "Tower", bs
m = engine.load_manifest(cfg, bs[0]["name"])
assert m["unraid_version"] == "7.0.1"
assert "foo" in m["inventory"]["plugins"] and "my-plex" in m["inventory"]["templates"]

# bz* wurde ausgeschlossen
import subprocess
listing = subprocess.run(["tar", "-tzf", os.path.join(engine.resolve_backup(cfg, bs[0]["name"]), "flash.tar.gz")], capture_output=True, text=True).stdout
assert "./config/Pro.key" in listing and "bzimage" not in listing, listing

# Verify
job = mgr.start("verify", "v", lambda j: engine.run_verify(j, cfg, bs[0]["name"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error

# Restore flash -> neuer Stick (nur config)
os.makedirs(newboot)
w(newboot + "/bzimage", "NEW")
sel = [{"id": "flash", "target": newboot, "only": ["./config"]},
       {"id": "appdata", "target": os.path.join(root, "restored-appdata"), "only": []}]
job = mgr.start("restore", "r", lambda j: engine.run_restore(j, cfg, bs[0]["name"], sel))
while job.state == "running": time.sleep(0.1)
for l in job.log: print(l["msg"])
assert job.state == "done", job.error
assert open(newboot + "/config/Pro.key").read() == "KEY"
assert open(newboot + "/bzimage").read() == "NEW"           # Kernel des neuen Sticks unangetastet
assert open(root + "/restored-appdata/plex/db.sqlite").read() == "DATA" * 1000

# Korruptes Archiv wird erkannt
p = os.path.join(engine.resolve_backup(cfg, bs[0]["name"]), "appdata.tar.gz")
with open(p, "ab") as f: f.write(b"junk")
job = mgr.start("verify", "v", lambda j: engine.run_verify(j, cfg, bs[0]["name"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "error"

# Pfad-Traversal im Backup-Namen
for bad in ("../x/2025-01-01_000000", "Tower/../../etc", "a/b/c"):
    try: engine.resolve_backup(cfg, bad); assert False, bad
    except ValueError: pass

# Ziel innerhalb der Quelle wird abgelehnt
cfg2 = dict(cfg, destination=appdata + "/bk")
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg2, ["appdata"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "error" and "innerhalb" in job.error

# Teilauswahl: nur plex aus appdata, Fortschritt in Bytes
w(appdata + "/sonarr/config.xml", "S" * 5000)
cfg3 = dict(cfg, destination=os.path.join(root, "dest3"))
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg3, ["appdata"], {"appdata": ["plex"]}))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error
assert job.bytes_total > 0 and job.bytes_done <= job.bytes_total
b3 = engine.list_backups(cfg3)[0]
lst = subprocess.run(["tar", "-tzf", os.path.join(engine.resolve_backup(cfg3, b3["name"]), "appdata.tar.gz")], capture_output=True, text=True).stdout
assert "plex/db.sqlite" in lst and "sonarr" not in lst, lst
assert engine.load_manifest(cfg3, b3["name"])["items"][0]["include"] == ["plex"]
# ungültige Auswahl
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg3, ["appdata"], {"appdata": ["../etc"]}))
while job.state == "running": time.sleep(0.1)
assert job.state == "error"

shutil.rmtree(root)
print("ALLE TESTS OK")
