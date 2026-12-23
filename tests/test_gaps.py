"""Lücken im Backup (gaps.py) und Inhalt der Erfolgsmeldung:  python3 tests/test_gaps.py"""
import datetime, os, sys, tempfile, time
os.environ["TZ"] = "Europe/Berlin"; time.tzset()
root = tempfile.mkdtemp(prefix="ubgaps-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_BOOT=os.path.join(root, "boot"), UB_APPDATA=os.path.join(root, "app"),
                  UB_DOMAINS=os.path.join(root, "dom"), UB_SYSTEM=os.path.join(root, "sys"), UB_DEST=os.path.join(root, "d"))
for d in ("boot/config", "app/plex", "app/sonarr", "app/immich", "app/altlast", "dom/Win", "sys/libvirt", "cfg"):
    os.makedirs(os.path.join(root, d))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, gaps, plans, runs, server

F = os.path.join(root, "cfg", "gaps.json")
conts = [{"name": n, "dirs": [n]} for n in ("immich", "plex", "sonarr")] + [{"name": "leer", "dirs": []}, {"name": "weg", "dirs": ["gibtsnicht"]}]
vms = [{"name": "Win", "dirs": ["Win"]}]
kids = lambda it: sorted(os.listdir(it["path"]))
cfg = engine.default_config()
cfg["targets"] = [{"id": "nas", "name": "NAS", "kind": "folder", "path": "/x", "enabled": True}]
cfg["schedule"] = {"enabled": True, "time": "03:00", "days": list(range(7))}
def T(day, hh, mm=0): return datetime.datetime(2026, 12, day, hh, mm).astimezone()
def L(**dirs): return {"full": {i: {"time": t.isoformat(), "target": "NAS"} for i, t in dirs.pop("full", {}).items()},
                       "dirs": {"appdata/" + k: {"time": t.isoformat(), "target": "NAS"} for k, t in dirs.items()}}
def rep(now, last, c=None, errs=()):
    c = c or cfg
    return {(g["key"], g["reason"]) for g in gaps.report(F, c, plans.overview(c, conts, vms, kids), last, {e: "x" for e in errs}, now)}
full = lambda t: {"flash": t, "libvirt": t}

# Zeitplan-Rechnung
s = {"time": "03:00", "days": [0]}                                            # montags; 21.12.2026 ist ein Montag
assert gaps.prev_due(s, T(21, 2, 59)) == T(14, 3) and gaps.prev_due(s, T(21, 3)) == T(21, 3) and gaps.prev_due(s, T(27, 12)) == T(21, 3)

# Beginn: alles läuft, VMs sind im Auslieferungszustand aus -> einmal melden, abhaken
day = T(20, 12)
ok = L(full=full(day), immich=day, plex=day, sonarr=day, altlast=day)
assert rep(day, ok) == {("v:Win", "off")}, rep(day, ok)
gaps.acknowledge(F, ["v:Win"]); assert rep(day, ok) == set()
# geplanter Lauf am 21. ohne plex: erst nach der Karenz melden
run = T(21, 3, 5); miss = L(full=full(run), immich=run, plex=day, sonarr=run, altlast=run)
assert rep(T(21, 6, 59), miss) == set() and rep(T(21, 7, 1), miss) == {("c:plex", "stale")}, rep(T(21, 7, 1), miss)
assert rep(T(21, 9), miss, errs=["nas"]) == {("t:nas", "target")}              # Stand unbekannt -> nichts behaupten
# abhaken geht nur bei bewussten Entscheidungen
gaps.acknowledge(F, ["c:plex"]); assert rep(T(21, 9), miss) == {("c:plex", "stale")}
# neuer Ordner und neuer Container ohne Backup sind noch keine Lücke, nach dem nächsten Lauf schon
os.makedirs(os.path.join(root, "app/neu")); conts.append({"name": "neu", "dirs": ["neu"]}); os.makedirs(os.path.join(root, "app/zusatz"))
good = L(full=full(run), immich=run, plex=run, sonarr=run, altlast=run)
assert rep(T(21, 10), good) == set(), rep(T(21, 10), good)
r22 = T(22, 3, 5); g22 = L(full=full(r22), immich=r22, plex=r22, sonarr=r22, altlast=r22)
assert rep(T(22, 9), g22) == {("c:neu", "stale")}
conts.pop(); os.rmdir(os.path.join(root, "app/neu")); os.rmdir(os.path.join(root, "app/zusatz"))

# „nur plex gemerkt“: genau der Fall, der unbemerkt blieb
c2 = dict(cfg, exclude_dirs={"appdata": ["immich", "sonarr", "altlast"]}, plans={"c:plex": {"schedule": "off", "targets": None}})
assert rep(T(22, 9), g22, c2) == {("c:immich", "off"), ("c:sonarr", "off"), ("appdata", "off"), ("c:plex", "manual")}, rep(T(22, 9), g22, c2)
gaps.acknowledge(F, ["c:immich", "c:plex"]); assert rep(T(22, 9), g22, c2) == {("c:sonarr", "off"), ("appdata", "off")}
# wieder eingeschaltet -> Haken verfällt; altes Backup zählt erst ab dem nächsten geplanten Lauf
old = L(full=full(r22), immich=T(1, 3), plex=r22, sonarr=r22, altlast=r22)
assert rep(T(22, 10), old) == set() and rep(T(23, 9), old) >= {("c:immich", "stale")}
assert ("c:immich", "off") in rep(T(23, 9), old, c2)
# kein Zeitplan / kein Ziel
c3 = dict(cfg, schedule=dict(cfg["schedule"], enabled=False))
assert rep(T(23, 9), g22, c3) == {("s:none", "schedule")}
gaps.acknowledge(F, ["s:none"]); assert rep(T(23, 9), g22, c3) == set()
assert rep(T(23, 9), g22, dict(cfg, targets=[])) == set()
print("Lücken OK")

# Benachrichtigung: einmal täglich, bei Neuem sofort am nächsten Tag, sonst wöchentlich
os.unlink(F); out = []
def send(t): out.append(t); return True
G = lambda *k: [{"key": x, "label": x, "reason": "off", "last": None} for x in k]
assert not gaps.check_due(F, T(1, 8, 59)) and gaps.check_due(F, T(1, 9))
assert gaps.daily(F, G("a"), send, T(1, 9)) and not gaps.check_due(F, T(1, 23)) and gaps.check_due(F, T(2, 9))
assert not gaps.daily(F, G("a"), send, T(2, 9)) and gaps.daily(F, G("a", "b"), send, T(3, 9)) and "a, b" in out[-1]
assert not gaps.daily(F, G("a"), send, T(4, 9)) and gaps.daily(F, G("a", "b"), send, T(5, 9))       # b war behoben und ist wieder da
assert not gaps.daily(F, G("a", "b"), send, T(11, 9)) and gaps.daily(F, G("a", "b"), send, T(12, 9))
assert not gaps.daily(F, [], send, T(13, 9)) and len(out) == 4
assert not gaps.daily(F, G("c"), lambda t: False, T(14, 9)) and gaps.daily(F, G("c"), send, T(15, 9))  # Versand gescheitert -> neu versuchen
print("Benachrichtigung OK")

# Erfolgsmeldung nennt den Inhalt, auch über mehrere Läufe
engine.containers_catalog = lambda appdata=None: conts
engine.vms_catalog = lambda domains=None: vms
by = {i["id"]: i for i in cfg["items"]}
a = dict(runs.contents([by["flash"], by["appdata"]], {"appdata": ["plex", "altlast"]}), targets=["NAS"], bytes=1024, dumps=["pg"])
assert a["containers"] == ["plex"] and a["folders"] == ["altlast"] and a["system"] == ["Unraid-Boot"], a
b = dict(runs.contents([by["appdata"], by["domains"]], {}), targets=["NAS", "B2"], bytes=1024)
assert b["containers"] == ["immich", "plex", "sonarr"] and b["vms"] == ["Win"], b
sent = []
server.notify.send_all = lambda t, title, text, level="info": sent.append((title, text)) or []
c4 = dict(cfg, notify={"on_success": True, "on_error": True, "on_gaps": True, "targets": [{"type": "gotify"}]})
server.load_config = lambda: c4
job = engine.Job("backup", "Backup"); job.state, job.finished, job.contents = "done", time.time(), [a, b]
server.on_job_finished(job); text = sent[-1][1]; print(text)
for want in ("Container (3): plex, immich, sonarr", "VMs (1): Win", "System: Unraid-Boot", "Weitere Ordner (1): altlast", "Datenbank-Dumps (1): pg", "Ziele: NAS, B2", "Neu gespeichert: 2.0 KB"):
    assert want in text, want
job.state, job.error = "error", "Ziel voll"; server.on_job_finished(job)
assert "Fehler: Ziel voll" in sent[-1][1] and "Trotzdem gesichert:\nContainer (3)" in sent[-1][1]
print("GAPS-TESTS OK")
