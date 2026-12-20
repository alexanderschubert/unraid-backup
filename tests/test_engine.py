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
cfg["stop_containers"] = False      # Tests dürfen niemals echte Container anhalten
cfg["stop_vms"] = False
cfg["db_dumps"] = {"enabled": False, "sqlite": False, "skip": []}   # Tests dürfen keine echten Container ansprechen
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

# ---- Steckbrief ------------------------------------------------------------
w(boot + "/config/network.cfg", 'IPADDR[0]="192.168.1.10"\nGATEWAY="192.168.1.1"\n')
w(boot + "/config/shares/media.cfg", 'shareUseCache="yes"\nshareAllocator="highwater"\n')
w(boot + "/config/plugins/evil.plg", '<PLUGIN name="evil" version="2025.01.01">')
w(boot + "/config/plugins/dockerMan/templates-user/my-<script>.xml",
  '<Container><Name>&lt;script&gt;alert(1)&lt;/script&gt;</Name><Repository>img</Repository>'
  '<Config Type="Port" Target="80">8080</Config></Container>')
w(boot + "/config/Pro.key", "KEY")
cfg4 = dict(cfg, destination=os.path.join(root, "dest4"))
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg4, ["flash", "appdata"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error
b4 = engine.list_backups(cfg4)[0]
page = open(os.path.join(engine.resolve_backup(cfg4, b4["name"]), "steckbrief.html"), encoding="utf-8").read()
assert "192.168.1.10" in page and "media" in page and "Pro.key" in page and "2025.01.01" in page
if not shutil.which("docker"):      # mit laufendem Docker kommen die Container von docker inspect, nicht aus den Templates
    assert "8080" in page
assert "<script>" not in page, "XSS im Steckbrief!"
if not shutil.which("docker"):
    assert "&lt;script&gt;" in page
m4 = engine.load_manifest(cfg4, b4["name"])
assert "plex" in [i for i in m4["items"] if i["id"] == "appdata"][0]["dirs"]

# ---- Einzelordner-Restore: nur plex, vorhandenes wird umbenannt -------------
tgt = os.path.join(root, "apptarget")
w(tgt + "/plex/old.txt", "OLD"); w(tgt + "/sonarr/keep.txt", "KEEP")
sel = [{"id": "appdata", "target": tgt, "only": ["./plex"], "rename_existing": True}]
job = mgr.start("restore", "r", lambda j: engine.run_restore(j, cfg4, b4["name"], sel))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error
assert open(tgt + "/plex/db.sqlite").read() == "DATA" * 1000
assert not os.path.exists(tgt + "/plex/old.txt")
assert any(d.startswith("plex.pre-restore-") for d in os.listdir(tgt))
assert open(tgt + "/sonarr/keep.txt").read() == "KEEP"      # andere Ordner unberührt

# ---- Benachrichtigung: Webhook + on_finish ----------------------------------
import http.server, threading, json as _json
import notify
got = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        got.append(_json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = "http://127.0.0.1:%d/hook" % srv.server_port
res = notify.send_all([{"type": "webhook", "url": url, "name": "t"},
                       {"type": "discord", "url": url},
                       {"type": "webhook", "url": "ftp://x"}], "Titel", "Text", "ok")
assert res[0][1] is None and res[1][1] is None and res[2][1] is not None
assert got[0]["title"] == "Titel" and "Titel" in got[1]["content"]
fin = []
mgr.on_finish = lambda j: fin.append(j.state)
job = mgr.start("verify", "v", lambda j: engine.run_verify(j, cfg4, b4["name"]))
while job.state == "running": time.sleep(0.1)
time.sleep(0.3)
assert fin == ["done"], fin

# ---- Verschlüsselung (age) -------------------------------------------------
if shutil.which("age") and shutil.which("age-keygen"):
    kg = subprocess.run(["age-keygen"], capture_output=True, text=True)
    pub = [l.split(": ")[1] for l in (kg.stdout + kg.stderr).splitlines() if "ublic key" in l][0]
    priv = [l for l in kg.stdout.splitlines() if l.startswith("AGE-SECRET-KEY-")][0]
    kg2 = subprocess.run(["age-keygen"], capture_output=True, text=True)
    wrong = [l for l in kg2.stdout.splitlines() if l.startswith("AGE-SECRET-KEY-")][0]
    cfg5 = dict(cfg, destination=os.path.join(root, "dest5"), compression="zstd" if shutil.which("zstd") else "gzip",
                encryption={"enabled": True, "recipient": pub})
    job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg5, ["flash", "appdata"]))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    b5 = engine.list_backups(cfg5)[0]
    assert b5["encrypted"] is True
    bdir5 = engine.resolve_backup(cfg5, b5["name"])
    m5 = engine.load_manifest(cfg5, b5["name"])
    assert all(i["file"].endswith(".age") and i["encrypted"] for i in m5["items"])
    assert m5["encryption"]["recipient"] == pub
    blob = open(os.path.join(bdir5, [i["file"] for i in m5["items"] if i["id"] == "appdata"][0]), "rb").read()
    assert b"DATAD" not in blob and b"plex" not in blob, "Klartext im verschlüsselten Archiv!"
    # Großes, kaum komprimierbares Archiv: die Schnellprüfung des Schlüssels muss auch hier greifen
    with open(os.path.join(appdata, "plex", "big.bin"), "wb") as bf:
        bf.write(os.urandom(3 * 1024 * 1024))
    job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg5, ["appdata"], {"appdata": ["plex"]}))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    bigb = engine.list_backups(cfg5)[0]
    bigf = os.path.join(engine.resolve_backup(cfg5, bigb["name"]), engine.load_manifest(cfg5, bigb["name"])["items"][0]["file"])
    kf = os.path.join(root, "k.txt"); open(kf, "w").write(priv + "\n"); wf = os.path.join(root, "w.txt"); open(wf, "w").write(wrong + "\n")
    assert engine.check_key(kf, bigf) is True and engine.check_key(wf, bigf) is False
    os.unlink(os.path.join(appdata, "plex", "big.bin"))
    # Verify (nur Prüfsumme) braucht keinen Schlüssel
    job = mgr.start("verify", "v", lambda j: engine.run_verify(j, cfg5, b5["name"]))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    # Restore ohne Schlüssel / mit falschem Schlüssel scheitert, mit richtigem klappt es
    t5 = os.path.join(root, "enc-restore")
    sel5 = [{"id": "appdata", "target": t5, "only": []}]
    for key, label in ((None, "ohne"), (wrong, "falsch")):
        job = mgr.start("restore", "r", lambda j, k=key: engine.run_restore(j, cfg5, b5["name"], sel5, k))
        while job.state == "running": time.sleep(0.1)
        assert job.state == "error", label
    job = mgr.start("restore", "r", lambda j: engine.run_restore(j, cfg5, b5["name"], sel5, priv))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    assert open(t5 + "/plex/db.sqlite").read() == "DATA" * 1000
    assert not [f for f in os.listdir("/dev/shm" if os.path.isdir("/dev/shm") else "/tmp") if f.startswith("ubkey-")], "Schlüsseldatei nicht gelöscht"
    # Manipulation am Archiv wird erkannt
    p5 = os.path.join(bdir5, "appdata" + [i for i in m5["items"] if i["id"] == "appdata"][0]["file"][len("appdata"):])
    data = bytearray(open(p5, "rb").read()); data[len(data) // 2] ^= 0xFF; open(p5, "wb").write(data)
    job = mgr.start("restore", "r", lambda j: engine.run_restore(j, cfg5, b5["name"], sel5, priv))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "error"
    print("Verschlüsselung OK")
else:
    print("(age nicht installiert – Verschlüsselungstests übersprungen)")

# ---- Datenbank-Dumps (gefälschtes docker im PATH) ----
fake = os.path.join(root, "fakebin"); os.makedirs(fake)
state = os.path.join(root, "dbstate"); os.makedirs(state)
open(os.path.join(fake, "docker"), "w").write("""#!/bin/sh
# ps -> zwei DB-Container + ein anderer
if [ "$1" = "ps" ]; then
  printf 'pg1\\tpostgres:16\\nmaria\\tlinuxserver/mariadb:latest\\nweb\\tnginx:latest\\nbroken\\tpostgres:15\\n'; exit 0; fi
if [ "$1" = "exec" ]; then
  shift; [ "$1" = "-i" ] && { shift; cat > "%(state)s/restored-$1"; exit 0; }
  c="$1"
  case "$c" in
    pg1) echo "-- PostgreSQL dump"; echo "CREATE TABLE t (id int); -- pg1 daten";;
    maria) echo "-- MariaDB dump"; echo "CREATE TABLE t (id int); -- maria daten";;
    broken) echo "pg_dumpall: Verbindung abgelehnt" >&2; exit 1;;
  esac; exit 0; fi
exit 0
""" % {"state": state})
os.chmod(os.path.join(fake, "docker"), 0o755)
oldpath = os.environ["PATH"]; os.environ["PATH"] = fake + ":" + oldpath
import dbdump
assert [c["name"] for c in dbdump.find_containers()] == ["pg1", "maria", "broken"]
assert dbdump.kind_of("tensorchord/pgvecto-rs:pg16") == "postgres" and dbdump.kind_of("lscr.io/linuxserver/mariadb") == "mysql"
assert dbdump.kind_of("nginx") is None and dbdump.kind_of("redis:7") is None

cfg6 = engine.default_config(); cfg6["compression"] = "gzip"; cfg6["stop_containers"] = False
cfg6["destination"] = os.path.join(root, "dest6"); cfg6["db_dumps"] = {"enabled": True, "sqlite": engine.which("sqlite3") is not None, "skip": []}
if engine.which("sqlite3"):
    subprocess.run(["sqlite3", appdata + "/plex/app.db", "CREATE TABLE x(v text); INSERT INTO x VALUES ('hallo');"], check=True)
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg6, ["appdata"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error       # ein fehlgeschlagener Dump bricht das Backup nicht ab
b6 = engine.list_backups(cfg6)[0]
m6 = engine.load_manifest(cfg6, b6["name"])
dbs = {d.get("container") or os.path.basename(d.get("source", "")): d for d in m6["databases"]}
assert dbs["pg1"]["ok"] and dbs["maria"]["ok"] and not dbs["broken"]["ok"] and "abgelehnt" in dbs["broken"]["error"], dbs
assert "web" not in dbs
assert not os.path.exists(os.path.join(engine.resolve_backup(cfg6, b6["name"]), "db", "broken.postgres.sql.gz"))
if engine.which("sqlite3"):
    assert dbs["app.db"]["ok"] and dbs["app.db"]["kind"] == "sqlite", dbs
assert len(b6["databases"]) == len(dbs)
# Verify prüft auch die Dumps
job = mgr.start("verify", "v", lambda j: engine.run_verify(j, cfg6, b6["name"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error
# Restore: SQL landet im Container
job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b6["name"], dbs["pg1"]["file"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done", job.error
assert "pg1 daten" in open(state + "/restored-pg1").read()
# nicht vorhandene/kaputte Dumps werden abgelehnt
job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b6["name"], dbs["broken"]["file"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "error"
# Manipulierter Dump wird erkannt
dp = os.path.join(engine.resolve_backup(cfg6, b6["name"]), dbs["maria"]["file"])
d = bytearray(open(dp, "rb").read()); d[-3] ^= 0xFF; open(dp, "wb").write(d)
job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b6["name"], dbs["maria"]["file"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "error" and "Prüfsumme" in job.error, job.error
# SQLite zurückspielen (Original wird als .pre-restore behalten)
if engine.which("sqlite3"):
    os.unlink(appdata + "/plex/app.db")
    job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b6["name"], dbs["app.db"]["file"]))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    out = subprocess.run(["sqlite3", appdata + "/plex/app.db", "SELECT v FROM x"], capture_output=True, text=True).stdout.strip()
    assert out == "hallo", out
# Deaktiviert / übersprungen
cfg6["db_dumps"] = {"enabled": True, "sqlite": False, "skip": ["pg1", "maria", "broken"]}
job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg6, ["appdata"]))
while job.state == "running": time.sleep(0.1)
assert job.state == "done" and "databases" not in engine.load_manifest(cfg6, engine.list_backups(cfg6)[0]["name"])
# Mit Verschlüsselung
if engine.which("age"):
    kp = subprocess.run(["age-keygen"], capture_output=True, text=True)
    pub6 = [l for l in (kp.stdout + kp.stderr).splitlines() if "age1" in l and "AGE-SECRET" not in l][0].split()[-1]
    priv6 = [l for l in kp.stdout.splitlines() if l.startswith("AGE-SECRET-KEY-")][0]
    cfg6["db_dumps"] = {"enabled": True, "sqlite": False, "skip": ["broken"]}
    cfg6["encryption"] = {"enabled": True, "recipient": pub6}
    job = mgr.start("backup", "t", lambda j: engine.run_backup(j, cfg6, ["appdata"]))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    b7 = engine.list_backups(cfg6)[0]; m7 = engine.load_manifest(cfg6, b7["name"])
    pg = [d for d in m7["databases"] if d["container"] == "pg1"][0]
    assert pg["encrypted"] and pg["file"].endswith(".age")
    assert b"pg1 daten" not in open(os.path.join(engine.resolve_backup(cfg6, b7["name"]), pg["file"]), "rb").read()
    job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b7["name"], pg["file"]))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "error"          # ohne Schlüssel
    os.unlink(state + "/restored-pg1")
    job = mgr.start("restore", "r", lambda j: engine.run_restore_db(j, cfg6, b7["name"], pg["file"], priv6))
    while job.state == "running": time.sleep(0.1)
    assert job.state == "done", job.error
    assert "pg1 daten" in open(state + "/restored-pg1").read()
os.environ["PATH"] = oldpath
print("Datenbank-Dumps OK")

# ---- Ping-Überwachung ----
import threading, http.server, urllib.parse
import notify
hits = []
class H(http.server.BaseHTTPRequestHandler):
    def _h(self):
        n = int(self.headers.get("Content-Length") or 0)
        hits.append((self.command, self.path, self.rfile.read(n).decode() if n else ""))
        self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
    do_GET = do_POST = _h
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % port
hc = {"type": "healthchecks", "url": base + "/ping/abc-123/"}
notify.ping(hc, "start"); notify.ping(hc, "success", "fertig"); notify.ping(hc, "fail", "kaputt"); notify.ping(hc, "log", "test")
assert [(h[0], h[1]) for h in hits] == [("POST", "/ping/abc-123/start"), ("POST", "/ping/abc-123"), ("POST", "/ping/abc-123/fail"), ("POST", "/ping/abc-123/log")], hits
assert hits[2][2] == "kaputt"
del hits[:]
ku = {"type": "kuma", "url": base + "/api/push/tok?ping="}
notify.ping(ku, "start"); notify.ping(ku, "success", "ok ä"); notify.ping(ku, "fail", "boom")
assert len(hits) == 2 and "status=up" in hits[0][1] and "status=down" in hits[1][1] and "msg=boom" in hits[1][1], hits
assert hits[0][1].startswith("/api/push/tok?ping=&status=up")
del hits[:]
un = {"type": "url", "url": base + "/x"}
notify.ping(un, "start"); notify.ping(un, "fail", "x"); notify.ping(un, "success")
assert [h[1] for h in hits] == ["/x"], hits
for bad in ({"type": "url", "url": "ftp://x"}, {"type": "healthchecks", "url": ""}, {"type": "nope", "url": base}):
    try: notify.ping(bad, "success"); raise SystemExit("sollte scheitern: %r" % bad)
    except ValueError: pass
# nicht erreichbar -> Exception (nach Wiederholungen)
try: notify.ping({"type": "url", "url": "http://127.0.0.1:1/x"}, "success"); raise SystemExit("sollte scheitern")
except SystemExit: raise
except Exception: pass
# JobManager-Hooks: start vor, finish nach dem Lauf; Fehler im Hook stören nicht
ev = []
m2 = engine.JobManager()
m2.on_start = lambda j: ev.append("start:" + j.kind)
m2.on_finish = lambda j: (ev.append("finish:" + j.state), 1 / 0)
j2 = m2.start("backup", "t", lambda j: None)
while j2.state == "running": time.sleep(0.05)
time.sleep(0.3)
assert "start:backup" in ev and "finish:done" in ev, ev
srv.shutdown()
print("Ping-Überwachung OK")

shutil.rmtree(root)
print("ALLE TESTS OK")
