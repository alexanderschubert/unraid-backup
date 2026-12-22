"""Nur betroffene Container/VMs stoppen und nach Abbruch wieder starten:  python3 tests/test_stop.py"""
import os, sys, tempfile
root = tempfile.mkdtemp(prefix="ubstop-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_BOOT=os.path.join(root, "b"), UB_DEST=os.path.join(root, "d"))
os.makedirs(os.path.join(root, "cfg"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine

calls = []
running = "id1\tbike\tghcr.io/x/biketracker\nid2\tbikedb\tpostgres:18\nid3\timmich\tghcr.io/immich-app/immich-server\n"
def fake_run(cmd, timeout=None):
    calls.append(cmd)
    return (0, running) if cmd[1] == "ps" else (0, "")
engine._run = fake_run
engine.which = lambda n: "/bin/" + n

class Job:
    def __init__(self, cancel_after=None): self.n, self.cancel_after = 0, cancel_after
    def say(self, *a): pass
    def check(self):
        self.n += 1
        if self.cancel_after is not None and self.n > self.cancel_after: raise engine.Cancelled()

cat = [{"name": "bike", "dirs": ["bike"]}, {"name": "bikedb", "dirs": ["bikedb"]}, {"name": "immich", "dirs": ["immich"]}, {"name": "redis", "dirs": []}]
assert engine.affected_by(cat, ["bike"]) == {"bike"}
assert engine.affected_by(cat, []) == set()
assert engine.affected_by(cat, None) == {"bike", "bikedb", "immich"}

# nur die Auswahl wird gestoppt
s = engine.stop_containers(Job(), [], {"bike"})
assert [n for _, n in s] == ["bike"] and [c[-1] for c in calls if c[1] == "stop"] == ["id1"], calls
# leere Auswahl stoppt nichts
calls.clear(); assert engine.stop_containers(Job(), [], set()) == [] and not [c for c in calls if c[1] == "stop"]
# Datenbank zuletzt stoppen, zuerst wieder starten
calls.clear(); s = engine.stop_containers(Job(), [])
assert [n for _, n in s][-1] == "bikedb", s
calls.clear(); engine.start_containers(Job(), s); assert calls[0][-1] == "id2", calls
# Abbruch mitten im Stoppen: das bereits Gestoppte steht in der Liste und wird wieder gestartet
done = []
try:
    engine.stop_containers(Job(cancel_after=1), done); raise SystemExit("nicht abgebrochen")
except engine.Cancelled:
    pass
assert len(done) == 1, done
print("STOP-TESTS OK")
