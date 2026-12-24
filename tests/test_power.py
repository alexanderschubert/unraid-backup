"""Rescue-System neu starten/ausschalten:  python3 tests/test_power.py"""
import json, os, sys, tempfile, threading, urllib.error, urllib.request
root = tempfile.mkdtemp(prefix="ubpower-")
os.environ.update(UB_CONFIG_DIR=root, UB_MODE="rescue", UB_BOOT=root + "/b", UB_DEST=root + "/d")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, power, server
from http.server import ThreadingHTTPServer

# nur eigene Mounts, tiefste zuerst, Leerzeichen im Pfad
tab = os.path.join(root, "mounts")
with open(tab, "w") as f:
    f.write("/dev/sda1 / ext4 rw 0 0\n/dev/sdb1 /mnt/ub/stick vfat rw 0 0\n//nas/b /mnt/ub/t-nas cifs rw 0 0\n"
            "/dev/sdc1 /mnt/ub/stick/a\\040b xfs rw 0 0\n/dev/sdd1 /mnt/ubx ext4 rw 0 0\n")
assert [m for m, _ in power.own_mounts("/mnt/ub", tab)] == ["/mnt/ub/stick/a b", "/mnt/ub/stick", "/mnt/ub/t-nas"]
# hängende Freigabe wird getrennt, Laufwerke nie mit -l; sync zuletzt
calls = []
def run(cmd, timeout):
    calls.append(cmd)
    return None if cmd == ["umount", "/mnt/ub/t-nas"] else 0
power.prepare("/mnt/ub", run, tab)
assert calls == [["umount", "/mnt/ub/stick/a b"], ["umount", "/mnt/ub/stick"], ["umount", "/mnt/ub/t-nas"], ["umount", "-l", "/mnt/ub/t-nas"], ["sync"]], calls
try:
    power.prepare("/mnt/ub", lambda c, t: None if c == ["sync"] else 0, tab); raise SystemExit("sync-Fehler nicht gemeldet")
except RuntimeError:
    pass
# Befehl kommt an
got = []
power.execute("reboot", 0, popen=got.append, which=lambda n, path=None: "/sbin/" + n).join()
assert got == [["/sbin/reboot"]], got

# HTTP
done = []
power.prepare = lambda r: done.append("prepare")
power.execute = lambda a: done.append(a)
srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
def post(body, hdr=True):
    r = urllib.request.Request("http://127.0.0.1:%d/api/power" % srv.server_port, json.dumps(body).encode(), {"X-Requested-With": "ub"} if hdr else {})
    try:
        return urllib.request.urlopen(r).status
    except urllib.error.HTTPError as e:
        return e.code
ok = {"action": "poweroff", "confirm": True}
assert post({"action": "poweroff"}) == 400 and post({"action": "rm", "confirm": True}) == 400 and post(ok, False) == 403 and not done
server.MODE = "docker"
assert post(ok) == 404 and not done                       # im normalen Container gibt es das nicht
server.MODE = "rescue"
ev = threading.Event()
job = server.JOBS.start("restore", "x", lambda j: ev.wait())
assert post(ok) == 409 and not done                       # laufender Auftrag schützt
ev.set()
while server.JOBS.busy(): pass
def broken(r): raise RuntimeError("x")
good, power.prepare = power.prepare, broken
assert post(ok) == 500 and not server.JOBS.closed          # nach einem Fehler geht es weiter
power.prepare = good
assert post(ok) == 200 and done == ["prepare", "poweroff"]
try:
    server.JOBS.start("backup", "x", lambda j: None); raise SystemExit("Auftrag trotz Herunterfahren gestartet")
except engine.Busy:
    pass
print("POWER-TESTS OK")
