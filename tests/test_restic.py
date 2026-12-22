"""Tests der restic-Hülle (braucht restic):  python3 tests/test_restic.py"""
import datetime, json, os, shutil, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import resticeng as R
import engine

if not R.binary():
    print("(restic nicht installiert – Tests übersprungen)")
    sys.exit(0)

root = tempfile.mkdtemp(prefix="ubrestic-")
repo_dir, src, pw = os.path.join(root, "repo"), os.path.join(root, "src"), os.path.join(root, "pw")
open(pw, "w").write("geheim-passwort\n")
def w(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(d)
for i in range(20):
    w(src + "/plex/f%02d.txt" % i, ("plex %d\n" % i) * 100)
w(src + "/nextcloud/db.txt", "nc daten\n" * 500)
w(src + "/nextcloud/cache/tmp.bin", "x" * 5000)
w(src + "/leer/.keep", "")

mgr = engine.JobManager()
def run(fn):
    j = mgr.start("t", "t", fn)
    while j.state == "running": time.sleep(0.05)
    return j

repo = R.Repo(repo_dir, pw, cache_dir=os.path.join(root, "cache"))
assert R.version(), "Version nicht lesbar"
assert repo.exists() is False
assert repo.ensure() is True and repo.ensure() is False and repo.exists()
# falsches Passwort wird erkannt
bad_pw = os.path.join(root, "pw-bad"); open(bad_pw, "w").write("falsch\n")
try:
    R.Repo(repo_dir, bad_pw, cache_dir=os.path.join(root, "cache2")).exists(); raise SystemExit("falsches Passwort nicht erkannt")
except R.ResticError as e:
    assert e.kind == "password", (e, e.kind)

# Backup eines Verzeichnisses mit Fortschritt, Ausschluss und Tags
prog = []
res = {}
def do_backup(j):
    res.update(repo.backup(j, src, ["run:2026-12-20_030000", "item:appdata"], "tower", excludes=["*/cache"], on_progress=lambda d, t: prog.append((d, t))))
j = run(do_backup); assert j.state == "done", j.error
assert res["snapshot_id"] and res["files_total"] >= 22 and not res["warnings"], res
snaps = repo.snapshots(["item:appdata"])
assert len(snaps) == 1 and snaps[0]["hostname"] == "tower" and "run:2026-12-20_030000" in snaps[0]["tags"]
# Ausschluss: cache/tmp.bin ist nicht im Snapshot
names = [c["name"] for c in repo.ls(snaps[0]["id"], src + "/nextcloud")]
assert names == ["db.txt"], names
# Verzeichnisliste (Kinder) eines Snapshots
kids = sorted(c["name"] for c in repo.ls(snaps[0]["id"], src))
assert kids == ["leer", "nextcloud", "plex"], kids

# Nur ausgewählte Unterordner
res2 = {}
j = run(lambda j: res2.update(repo.backup(j, src, ["run:2026-12-20_030000", "item:partial"], "tower", only=["plex"])))
assert j.state == "done", j.error
sp = repo.snapshots(["item:partial"])[0]
assert sorted(c["name"] for c in repo.ls(sp["id"], src)) == ["plex"], repo.ls(sp["id"], src)

# Befehl als Quelle (Datenbank-Dump)
j = run(lambda j: res.update(repo.backup_command(j, ["sh", "-c", "echo '-- dump'; echo 'CREATE TABLE t;'"], "/db/pg1.sql", ["run:2026-12-20_030000", "db:pg1"], "tower")))
assert j.state == "done", j.error
dsnap = repo.snapshots(["db:pg1"])
assert len(dsnap) == 1 and b"CREATE TABLE t" in repo.dump(dsnap[0]["id"], "/db/pg1.sql")
# fehlschlagender Befehl: Fehler, und kein halber Snapshot bleibt zurück
before = len(repo.snapshots())
j = run(lambda j: repo.backup_command(j, ["sh", "-c", "echo teil; echo 'pg_dump: Verbindung abgelehnt' >&2; exit 3"], "/db/kaputt.sql", ["db:kaputt"], "tower"))
assert j.state == "error" and "abgelehnt" in j.error, j.error
assert len(repo.snapshots()) == before and not repo.snapshots(["db:kaputt"])

# Meta-Snapshot (manifest.json) -> vollständiger Lauf
meta_dir = os.path.join(root, "meta"); w(meta_dir + "/manifest.json", json.dumps({"hallo": "welt"}))
j = run(lambda j: repo.backup(j, meta_dir, ["run:2026-12-20_030000", "meta"], "tower"))
assert j.state == "done", j.error
all_snaps = repo.snapshots()
comp = R.complete_runs(all_snaps)
assert [c[0] for c in comp] == ["2026-12-20_030000"] and len(comp[0][1]) == 4, [(c[0], len(c[1])) for c in comp]
assert json.loads(repo.dump(comp[0][2]["id"], meta_dir + "/manifest.json")) == {"hallo": "welt"}

# Wiederherstellen: ganz, Unterpfad, einzelner Ordner
t1 = os.path.join(root, "r1")
rprog = []
j = run(lambda j: repo.restore(j, snaps[0]["id"], t1, subpath=src, on_progress=lambda d, t: rprog.append((d, t))))
assert j.state == "done", j.error
assert open(t1 + "/plex/f05.txt").read() == "plex 5\n" * 100 and not os.path.exists(t1 + "/nextcloud/cache")
t2 = os.path.join(root, "r2")
j = run(lambda j: repo.restore(j, snaps[0]["id"], t2, subpath=src, include=["/nextcloud"]))
assert j.state == "done" and os.path.exists(t2 + "/nextcloud/db.txt") and not os.path.exists(t2 + "/plex"), j.error
# ungültige Snapshot-ID wird abgelehnt (kein Argument-Einschleusen)
for bad in ("--help", "abc", "x; rm -rf /", ""):
    try: repo.dump(bad, "/x"); raise SystemExit("ID %r akzeptiert" % bad)
    except R.ResticError: pass

# Prüfung
repo.check(); repo.check(read_data_subset="50%")

# Notfallschlüssel: zweites Passwort öffnet dasselbe Repository
assert repo.key_count() == 1
repo.key_add("notfall-schluessel-123")
assert repo.key_count() == 2
em = os.path.join(root, "pw-em"); open(em, "w").write("notfall-schluessel-123")
assert len(R.Repo(repo_dir, em, cache_dir=os.path.join(root, "cache3")).snapshots()) == len(all_snaps)

# Abbruch
for i in range(200):
    w(src + "/gross/f%03d.bin" % i, os.urandom(200000).hex())
def slow(j):
    repo.backup(j, src, ["x"], "tower")
j = mgr.start("t", "t", slow)
time.sleep(0.4); j.cancel()
while j.state == "running": time.sleep(0.05)
assert j.state == "cancelled", j.state

# Aufbewahrung: reine Logik
def ts(d, h=3): return (datetime.datetime(2026, 12, 20, h) - datetime.timedelta(days=d)).strftime("%Y-%m-%d_%H%M%S")
allts = [ts(d) for d in range(0, 40)]
assert R.select_keep(allts, keep_last=7) == set(allts[:7])
assert R.select_keep(allts, keep_last=0) == set(allts)                       # 0 = alle behalten
k = R.select_keep(allts, keep_last=3, keep_daily=0, keep_weekly=4, keep_monthly=2)
assert set(allts[:3]) <= k and len(k) <= 3 + 4 + 2 and len(k) >= 5, sorted(k)
two_per_day = [ts(0, 3), ts(0, 15), ts(1, 3), ts(1, 15)]
assert R.select_keep(two_per_day, keep_last=0, keep_daily=2) == {ts(0, 15), ts(1, 15)}  # neuester je Tag

# Aufbewahrung mit echten Snapshots: Läufe werden komplett entfernt, unvollständige junge bleiben
repo2 = R.Repo(os.path.join(root, "repo2"), pw, cache_dir=os.path.join(root, "cache4")); repo2.ensure()
tiny = os.path.join(root, "tiny"); w(tiny + "/a", "a")
stamps = [ts(d) for d in (0, 1, 2, 3)]
for st in stamps:
    for tag in ("item:x", "meta"):
        j = run(lambda j: repo2.backup(j, tiny, ["run:" + st, tag], "tower")); assert j.state == "done", j.error
old_incomplete = ts(5); fresh_incomplete = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
for st in (old_incomplete, fresh_incomplete):
    run(lambda j: repo2.backup(j, tiny, ["run:" + st, "item:x"], "tower"))
ids, dropped = R.runs_to_forget(repo2.snapshots(), keep_last=2)
assert sorted(dropped) == sorted([stamps[2], stamps[3], old_incomplete]), dropped
assert len(ids) == 5          # 2 Läufe à 2 Snapshots + 1 unvollständiger
repo2.forget_ids(ids, prune=True)
left = {s_[0] for s_ in R.complete_runs(repo2.snapshots())}
assert left == set(stamps[:2]), left
assert any(R.tag_value(s_, "run") == fresh_incomplete for s_ in repo2.snapshots())
repo2.check()

shutil.rmtree(root)
print("RESTIC-TESTS OK (restic %s)" % R.version())
