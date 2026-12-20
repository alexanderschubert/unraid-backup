"""Protokoll (history.json) und Notfallblatt:  python3 tests/test_history.py"""
import json, os, sys, tempfile, time
root = tempfile.mkdtemp(prefix="ubhist-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_DEST=os.path.join(root, "dest"), UB_BOOT=root, UB_APPDATA=root)
os.makedirs(os.path.join(root, "cfg"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, server, runs

mgr = engine.JobManager()
def run(fn, kind="backup"):
    j = mgr.start(kind, "Titel " + kind, fn)
    while j.state == "running": time.sleep(0.02)
    return j

def ok(j): j.say("Hallo"); j.say("Achtung", "warn"); j.result = {"bytes": 1234, "name": "@x/2026-01-01_000000"}
def bad(j): raise RuntimeError("kaputt")
def cancel(j): raise engine.Cancelled()

for fn, kind in ((ok, "backup"), (bad, "restore"), (cancel, "verify")):
    server.record_history(run(fn, kind))
h = server.load_history()
assert [e["kind"] for e in h] == ["verify", "restore", "backup"] and [e["state"] for e in h] == ["cancelled", "error", "done"], h
b = h[2]
assert b["bytes"] == 1234 and b["warnings"] == 1 and b["summary"]["name"].startswith("@x") and b["finished"] >= b["started"]
assert [l["msg"] for l in b["log"]][:2] == ["Hallo", "Achtung"] and b["log"][1]["level"] == "warn"
assert h[1]["error"] == "kaputt"
assert oct(os.stat(server.HISTORY_FILE).st_mode & 0o777) == "0o600"
# laufende Jobs werden nicht gespeichert
j = mgr.start("backup", "t", lambda j: time.sleep(0.5)); server.record_history(j); assert len(server.load_history()) == 3
while j.state == "running": time.sleep(0.05)
# sehr langes Protokoll wird gekürzt (Anfang und Ende bleiben), Liste ist begrenzt
def long(j):
    for i in range(2000): j.say("Zeile %d" % i)
server.record_history(run(long))
e = server.load_history()[0]
assert len(e["log"]) <= server.HISTORY_LOG_LINES and e["log"][0]["msg"] == "Zeile 0" and e["log"][-1]["msg"] == "Zeile 1999" and any("ausgelassen" in l["msg"] for l in e["log"])
for _ in range(server.HISTORY_MAX + 5): server.record_history(run(ok))
assert len(server.load_history()) == server.HISTORY_MAX
# kaputte Datei -> leere Liste
open(server.HISTORY_FILE, "w").write("{kaputt")
assert server.load_history() == []
# Notfallblatt enthält Schlüssel und Ziele, aber keine Geheimnisse
runs.configure(os.path.join(root, "cfg"))
cfg = {"targets": [{"id": "a", "name": "NAS", "kind": "smb", "host": "10.0.0.2", "share": "b", "subpath": "x", "user": "u", "password": "geheim"},
                   {"id": "b", "name": "Cloud", "kind": "s3", "endpoint": "s3.x.com", "bucket": "bkt", "prefix": "p", "access_key": "AK123", "secret_key": "SEKRET"}]}
assert server.emergency_sheet(cfg)["key"] is None
key, _ = runs.create_emergency({"targets": []})
sheet = server.emergency_sheet(cfg)
assert sheet["key"] == key and [t["name"] for t in sheet["targets"]] == ["NAS", "Cloud"]
dump = json.dumps(sheet)
assert "geheim" not in dump and "SEKRET" not in dump and "10.0.0.2" in dump
print("HISTORY-TESTS OK")
