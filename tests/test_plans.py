"""Zeitpläne und Ziele je Quelle (plans.py), Aufbewahrung je Plan:  python3 tests/test_plans.py"""
import datetime, os, sys, tempfile
root = tempfile.mkdtemp(prefix="ubplans-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_BOOT=os.path.join(root, "boot"), UB_APPDATA=os.path.join(root, "app"),
                  UB_DOMAINS=os.path.join(root, "dom"), UB_SYSTEM=os.path.join(root, "sys"), UB_DEST=os.path.join(root, "d"))
for d in ("boot/config", "app/plex", "app/sonarr", "app/immich", "app/immich-db", "app/altlast", "app/sperrig", "dom/Win", "dom/HAOS", "sys/libvirt"):
    os.makedirs(os.path.join(root, d))
os.makedirs(os.path.join(root, "cfg"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, plans, resticeng as R, server

cfg = engine.default_config()
cfg["targets"] = [{"id": "nas", "name": "NAS", "kind": "folder", "path": "/x"}, {"id": "b2", "name": "B2", "kind": "folder", "path": "/y"}]
for it in cfg["items"]:
    it["enabled"] = it["id"] in ("flash", "appdata", "libvirt", "domains")
conts = [{"name": "plex", "dirs": ["plex"]}, {"name": "sonarr", "dirs": ["sonarr"]}, {"name": "immich_server", "dirs": ["immich"]},
         {"name": "immich_postgres", "dirs": ["immich", "immich-db"]}, {"name": "nur-share", "dirs": []}]
vms = [{"name": "Win", "dirs": ["Win"]}, {"name": "HAOS", "dirs": ["HAOS"]}]
kids = lambda it: sorted(os.listdir(it["path"]))
def grp(**kw): return plans.groups(cfg, conts, vms, kids, **kw)

# Standard: alles im Standardplan, je Quelle eine Gruppe; Container-Einheiten ergeben zusammen ihre Ordner
g = grp()
assert len(g) == 1 and g[0]["schedule"] == "standard" and g[0]["targets"] is None, g
assert sorted(g[0]["ids"]) == ["appdata", "domains", "flash", "libvirt"], g[0]["ids"]
assert sorted(g[0]["selection"]["appdata"]) == ["altlast", "immich", "immich-db", "plex", "sonarr", "sperrig"]
assert sorted(g[0]["selection"]["domains"]) == ["HAOS", "Win"]
us = {u["key"]: u for u in plans.units(cfg, conts, vms, kids)}
assert us["c:plex"]["dirs"] == ["plex"] and us["appdata"]["kind"] == "rest" and sorted(us["appdata"]["dirs"]) == ["altlast", "sperrig"] and "c:nur-share" not in us

# Eigene Pläne: Container sonarr stündlich nur auf NAS, Windows-VM wöchentlich, appdata-Plan gilt für Container ohne eigenen Plan
cfg["schedules"] = [{"id": "stuendlich", "name": "Stündlich", "time": "00:00", "days": [0, 1, 2, 3, 4, 5, 6]}, {"id": "woche", "name": "Wöchentlich", "time": "02:00", "days": [6]}]
cfg["plans"] = {"c:sonarr": {"schedule": "stuendlich", "targets": ["nas"]}, "v:Win": {"schedule": "woche", "targets": None}, "libvirt": {"schedule": "off", "targets": None}}
g = {(x["schedule"], str(x["targets"])): x for x in grp()}
assert set(g) == {("standard", "None"), ("stuendlich", "['nas']"), ("woche", "None")}, set(g)       # "off" fehlt (nur manuell)
assert g[("stuendlich", "['nas']")]["selection"] == {"appdata": ["sonarr"]} and g[("stuendlich", "['nas']")]["ids"] == ["appdata"]
assert g[("woche", "None")]["selection"] == {"domains": ["Win"]}
assert "libvirt" not in g[("standard", "None")]["ids"] and "sonarr" not in g[("standard", "None")]["selection"]["appdata"] and "HAOS" in g[("standard", "None")]["selection"]["domains"]
assert [x["schedule"] for x in grp(schedule="woche")] == ["woche"]
assert any("libvirt" in x["ids"] for x in grp(include_off=True))                                       # „Jetzt sichern“ nimmt auch manuelle mit
# Container erbt den Plan seiner Quelle (appdata)
cfg["plans"]["appdata"] = {"schedule": "woche", "targets": ["b2"]}
g = {(x["schedule"], str(x["targets"])): x for x in grp()}
assert sorted(g[("woche", "['b2']")]["selection"]["appdata"]) == ["altlast", "immich", "immich-db", "plex", "sperrig"], g[("woche", "['b2']")]
# Container abschalten: Ordner fällt weg, geteilter Ordner bleibt über den anderen Container
cfg["sources_off"] = ["c:immich_postgres", "c:plex"]
sel = [u for u in plans.units(cfg, conts, vms, kids) if u["key"] == "c:immich_server"][0]["dirs"]
assert sel == ["immich"] and "plex" not in str(grp(include_off=True)) and "immich-db" not in str(grp(include_off=True))
cfg["sources_off"] = []
# Abwahl (exclude_dirs) wirkt mit
cfg["exclude_dirs"] = {"appdata": ["sperrig", "plex"]}
assert "sperrig" not in str(grp(include_off=True)) and "plex" not in [d for x in grp(include_off=True) for d in x["selection"].get("appdata", [])]
cfg["exclude_dirs"] = {}
# Ohne Docker (leerer Katalog): ganze Quelle
us2 = plans.units(cfg, [], [], kids); assert [u for u in us2 if u["item"] == "appdata"][0]["dirs"] is None
# gelöschter Zeitplan / unbekanntes Ziel fallen auf Standard zurück
cfg["plans"] = {"c:plex": {"schedule": "gibtsnicht", "targets": ["weg"]}}
assert plans.plan_of(cfg, "c:plex") == ("standard", None)

# Schalter der Übersicht: frühere Abwahl der Ordner wird aufgehoben, andere Zeilen bleiben, wie sie sind
def on_keys(c): return {r["key"] for l in ("containers", "vms") for r in plans.overview(c, conts, vms, kids)[l] if r["enabled"]}
def sw(c, keys, on): return dict(c, **plans.set_enabled(c, keys, on, conts, vms, kids))
c4 = dict(cfg, plans={}, exclude_dirs={"appdata": ["altlast", "immich", "immich-db", "sonarr", "sperrig"]})     # „nur plex“ gemerkt
vm_on = {"v:Win", "v:HAOS"}
assert on_keys(c4) == {"c:plex"} | vm_on, on_keys(c4)
c5 = sw(c4, ["c:sonarr"], True); assert on_keys(c5) == {"c:plex", "c:sonarr"} | vm_on, on_keys(c5)
assert "sonarr" in [d for x in plans.groups(c5, conts, vms, kids) for d in x["selection"].get("appdata", [])]
c5 = sw(c5, ["c:immich_server"], True); assert on_keys(c5) == {"c:plex", "c:sonarr", "c:immich_server"} | vm_on       # geteilter Ordner
c5 = sw(c5, ["appdata"], True); assert "appdata" in on_keys(c5) and "c:immich_postgres" not in on_keys(c5)              # weitere Ordner
c5 = sw(c5, ["appdata", "c:plex"], False); assert on_keys(c5) == {"c:sonarr", "c:immich_server"} | vm_on
c5 = sw(c5, ["c:plex", "c:immich_postgres"], True); assert on_keys(c5) == {"c:plex", "c:sonarr", "c:immich_server", "c:immich_postgres"} | vm_on
c6 = dict(c4, exclude_dirs={}, items=[dict(i, enabled=i["enabled"] and i["id"] != "appdata") for i in c4["items"]])    # Quelle aus -> nur Gewähltes geht an
assert on_keys(c6) == vm_on and on_keys(sw(c6, ["c:plex"], True)) == {"c:plex"} | vm_on
assert not next(i for i in sw(c4, ["flash"], False)["items"] if i["id"] == "flash")["enabled"]
for bad in (lambda: sw(c4, ["c:gibtsnicht"], True), lambda: plans.set_enabled(c4, ["appdata"], False, [], [], kids)):
    try: bad(); raise SystemExit("Fehler erwartet")
    except ValueError: pass

# sanitize
c2 = plans.sanitize({"schedules": [{"id": "ok", "name": "Nachts", "time": "01:30", "days": [1, 2, 9]}, {"id": "standard", "time": "01:00", "days": [1]}, {"id": "BAD ID", "time": "01:00", "days": [1]},
                                   {"id": "ohnezeit", "time": "x", "days": [1]}, {"id": "keintag", "time": "01:00", "days": []}],
                     "plans": {"c:plex": {"schedule": "ok", "targets": ["nas", "unbekannt"]}, "c:x": {"schedule": "ok"}, "c:y": {"schedule": "standard", "targets": None}, "flash": {"schedule": "standard", "targets": None},
                               "../evil": {"schedule": "ok"}, "libvirt": {"schedule": "löschen"}},
                     "sources_off": ["c:plex", "../x", "v:Win", 5]}, dict(cfg, schedules=[], plans={}, sources_off=[]))
assert [x["id"] for x in c2["schedules"]] == ["ok"] and c2["schedules"][0]["days"] == [1, 2]
assert c2["plans"] == {"c:plex": {"schedule": "ok", "targets": ["nas"]}, "c:x": {"schedule": "ok", "targets": None}, "c:y": {"schedule": "standard", "targets": None}}, c2["plans"]
assert c2["sources_off"] == ["c:plex", "v:Win"]
# Zeitplan löschen -> Pläne dazu verschwinden
c3 = plans.sanitize({"schedules": []}, dict(c2)); assert c3["plans"] == {"c:y": {"schedule": "standard", "targets": None}}, c3["plans"]
print("Gruppen OK")

# Server: nächster Lauf über alle Zeitpläne, Konfiguration speichern
now = datetime.datetime(2026, 12, 21, 12, 0)        # Montag
cfgs = dict(cfg, schedule={"enabled": True, "time": "03:00", "days": [0]}, schedules=[{"id": "n", "name": "N", "time": "13:30", "days": [0]}])
assert server.next_run(cfgs, now) == datetime.datetime(2026, 12, 21, 13, 30)
cfgs["schedule"]["enabled"] = False; cfgs["schedules"] = []; assert server.next_run(cfgs, now) is None
saved = server.sanitize_config({"targets": [{"id": "nas", "name": "NAS", "kind": "folder", "path": "/x"}], "schedules": [{"id": "n", "name": "N", "time": "04:00", "days": [1]}],
                                "plans": {"c:plex": {"schedule": "n", "targets": ["nas"]}}, "sources_off": ["c:radarr"]})
assert saved["plans"]["c:plex"]["targets"] == ["nas"] and saved["sources_off"] == ["c:radarr"] and saved["schedules"][0]["id"] == "n"

# Aufbewahrung je Plan: stündliche Läufe verdrängen die täglichen nicht
def snap(i, ts, tags): return {"id": "%08x" % i, "time": "2026-12-20T00:00:00Z", "tags": ["run:" + ts] + tags, "hostname": "t"}
snaps, i = [], 0
base = datetime.datetime(2026, 12, 20, 12, 0, 0)
for h in range(10):                                   # 10 stündliche Läufe
    ts = (base + datetime.timedelta(hours=h)).strftime("%Y-%m-%d_%H%M%S"); i += 1
    snaps += [snap(i, ts, ["meta", "plan:stuendlich"]), snap(1000 + i, ts, ["item:appdata"])]
for d in range(4):                                    # 4 tägliche Läufe (Standard, auch ohne Plan-Tag = Standard)
    ts = (base - datetime.timedelta(days=d + 1)).strftime("%Y-%m-%d_%H%M%S"); i += 1
    snaps += [snap(i, ts, ["meta"] + (["plan:standard"] if d % 2 else [])), snap(1000 + i, ts, ["item:flash"])]
ids, dropped = R.runs_to_forget(snaps, keep_last=3)
kept_ts = {t for t in (R.tag_value(s, "run") for s in snaps) if t not in dropped}
hourly_kept = [t for t in kept_ts if t >= base.strftime("%Y-%m-%d_%H%M%S")]; daily_kept = [t for t in kept_ts if t < base.strftime("%Y-%m-%d_%H%M%S")]
assert len(hourly_kept) == 3 and len(daily_kept) == 3, (len(hourly_kept), len(daily_kept))
print("PLANS-TESTS OK")
