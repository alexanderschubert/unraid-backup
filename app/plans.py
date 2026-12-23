"""Zeitpläne und Ziele je Quelle.

Eine *Einheit* ist, was einzeln geplant werden kann: eine Quelle (Unraid-Boot, VM-Definitionen, eigener Ordner …),
ein Docker-Container (seine Ordner in appdata) oder eine VM (ihre Ordner in domains). Container/VMs erben Zeitplan und
Ziele der Quelle „appdata“ bzw. „domains“, solange sie keinen eigenen Plan haben.

cfg["schedule"]   Standard-Zeitplan {enabled,time,days}
cfg["schedules"]  weitere Zeitpläne [{id,name,time,days}]
cfg["plans"]      {schlüssel: {"schedule": "standard"|id|"off", "targets": None|[ids]}}
cfg["sources_off"] abgeschaltete Container/VMs ["c:plex", "v:Windows 11"]
Schlüssel: Quell-ID ("flash", "appdata", …), "c:<Container>", "v:<VM>"
"""
import re

STANDARD = "standard"
OFF = "off"
SCHED_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")


def schedule_list(cfg):
    """Alle Zeitpläne: Standard zuerst."""
    s = cfg.get("schedule") or {}
    out = [{"id": STANDARD, "name": "Standard", "time": s.get("time", "03:00"), "days": s.get("days", list(range(7))),
            "enabled": bool(s.get("enabled"))}]
    for x in cfg.get("schedules") or []:
        out.append({"id": x["id"], "name": x.get("name") or x["id"], "time": x["time"], "days": x.get("days", list(range(7))), "enabled": True})
    return out


def plan_of(cfg, key, parent=None):
    """(Zeitplan-ID, Ziele|None) einer Einheit; Container/VMs fallen auf ihre Quelle (`parent`) zurück."""
    plans = cfg.get("plans") or {}
    p = plans.get(key)
    if p is None and parent:
        p = plans.get(parent)
    p = p or {}
    sched = p.get("schedule") or STANDARD
    valid = {s["id"] for s in schedule_list(cfg)} | {OFF}
    if sched not in valid:
        sched = STANDARD                      # gelöschter Zeitplan -> Standard
    tg = p.get("targets")
    if tg is not None:
        known = {t["id"] for t in cfg.get("targets", [])}
        tg = [t for t in tg if t in known]
    return sched, (tg if tg else None)


def units(cfg, containers, vms, children_of):
    """Alle planbaren Einheiten (nur aktivierte Quellen).
    containers/vms: Kataloge (engine.containers_catalog/vms_catalog). children_of(item) -> Liste der Unterordner.
    -> [{key, kind, item, label, dirs (None = ganze Quelle), schedule, targets}]"""
    import os
    off = set(cfg.get("sources_off") or [])
    excl = cfg.get("exclude_dirs") or {}
    res = []
    for it in cfg.get("items", []):
        if not it.get("enabled") or not os.path.isdir(it["path"]):
            continue
        iid = it["id"]
        cat = containers if iid == "appdata" else vms if iid == "domains" else None
        if cat is not None and (cat or excl.get(iid)):
            kids = [k for k in children_of(it) if k not in set(excl.get(iid, []))]
            kidset = set(kids)
            prefix = "c:" if iid == "appdata" else "v:"
            claimed = set()
            for c in cat:
                claimed |= set(c["dirs"])                       # auch Ordner abgeschalteter Container gehören nicht zum Rest
                dirs = [d for d in c["dirs"] if d in kidset]
                if not dirs or prefix + c["name"] in off:
                    continue
                s, t = plan_of(cfg, prefix + c["name"], parent=iid)
                res.append({"key": prefix + c["name"], "kind": "container" if iid == "appdata" else "vm", "item": iid,
                            "label": c["name"], "dirs": dirs, "schedule": s, "targets": t})
            rest = [k for k in kids if k not in claimed]
            if rest:
                s, t = plan_of(cfg, iid)
                res.append({"key": iid, "kind": "rest", "item": iid, "label": it["label"], "dirs": rest, "schedule": s, "targets": t})
        else:
            s, t = plan_of(cfg, iid)
            res.append({"key": iid, "kind": "item", "item": iid, "label": it["label"], "dirs": None, "schedule": s, "targets": t})
    return res


def groups(cfg, containers, vms, children_of, schedule=None, include_off=False):
    """Einheiten -> Läufe. Je (Zeitplan, Ziele) ein Lauf. schedule=None: alle Zeitpläne; include_off: auch manuelle Einheiten.
    -> [{schedule, targets, ids, selection, keys}]"""
    out = {}
    for u in units(cfg, containers, vms, children_of):
        if schedule is not None and u["schedule"] != schedule:
            continue
        if u["schedule"] == OFF and not include_off and schedule != OFF:
            continue
        gk = (u["schedule"], tuple(u["targets"]) if u["targets"] else None)
        g = out.setdefault(gk, {"schedule": u["schedule"], "targets": list(u["targets"]) if u["targets"] else None,
                                "ids": [], "selection": {}, "keys": []})
        if u["item"] not in g["ids"]:
            g["ids"].append(u["item"])
        if u["dirs"] is not None:
            g["selection"].setdefault(u["item"], [])
            for d in u["dirs"]:
                if d not in g["selection"][u["item"]]:
                    g["selection"][u["item"]].append(d)
        g["keys"].append(u["key"])
    # Quellen mit Ordnerauswahl, die komplett (alle Ordner) dabei sind, brauchen keine Auswahl
    return sorted(out.values(), key=lambda g: (g["schedule"], str(g["targets"])))


def sanitize(cfg_in, cfg):
    """Prüft schedules/plans/sources_off aus der Oberfläche und schreibt sie in cfg (bestehende Werte bleiben, wenn nichts kommt)."""
    ex_ids = set()
    sch = cfg_in.get("schedules")
    if isinstance(sch, list):
        out = []
        for x in sch[:20]:
            if not isinstance(x, dict) or not SCHED_ID_RE.match(str(x.get("id", ""))) or x["id"] in (STANDARD, OFF) or x["id"] in ex_ids:
                continue
            if not re.match(r"^\d{2}:\d{2}$", str(x.get("time", ""))):
                continue
            days = [d for d in x.get("days", []) if d in range(7)]
            if not days:
                continue
            ex_ids.add(x["id"])
            out.append({"id": x["id"], "name": str(x.get("name", "")).strip()[:40] or x["id"], "time": x["time"], "days": sorted(set(days))})
        cfg["schedules"] = out
    pl = cfg_in.get("plans")
    if isinstance(pl, dict):
        valid = {s["id"] for s in schedule_list(cfg)} | {OFF}
        known_t = {t["id"] for t in cfg.get("targets", [])}
        out = {}
        for k, v in pl.items():
            if not re.match(r"^([cv]:[^\x00-\x1f/]{1,128}|[a-z0-9_-]{1,32})$", str(k)) or not isinstance(v, dict):
                continue
            s = v.get("schedule") or STANDARD
            if s not in valid:
                s = STANDARD
            t = v.get("targets")
            t = [x for x in t if isinstance(x, str) and x in known_t] if isinstance(t, list) else None
            if s == STANDARD and not t and not re.match(r"^[cv]:", str(k)):
                continue                          # Quellen: Standard ist der Normalfall -> nicht speichern (Container/VMs behalten ihn ausdrücklich)
            out[k] = {"schedule": s, "targets": t or None}
        cfg["plans"] = out
    off = cfg_in.get("sources_off")
    if isinstance(off, list):
        cfg["sources_off"] = sorted({x for x in off if isinstance(x, str) and re.match(r"^[cv]:[^\x00-\x1f/]{1,128}$", x)})[:500]
    # gelöschte Zeitpläne in den Plänen zurücksetzen
    valid = {s["id"] for s in schedule_list(cfg)} | {OFF}
    cfg["plans"] = {k: v for k, v in (cfg.get("plans") or {}).items() if v.get("schedule") in valid}
    return cfg


def overview(cfg, containers, vms, children_of, size_of=None):
    """Alles, was die Übersicht zeigt – auch abgeschaltete Container/VMs.
    -> {"items": [...], "appdata": {...}|None, "domains": {...}|None, "containers": [...], "vms": [...], "schedules": [...]}
    size_of(item_id, dirname) -> Bytes|None"""
    import os
    off = set(cfg.get("sources_off") or [])
    excl = cfg.get("exclude_dirs") or {}
    plans_ = cfg.get("plans") or {}

    def eff(key, parent=None):
        s, t = plan_of(cfg, key, parent=parent)
        return {"schedule": s, "targets": t, "own": key in plans_,
                "inherited": key not in plans_ and bool(parent) and parent in plans_}

    def total(iid, dirs):
        if not size_of:
            return None
        vals = [size_of(iid, d) for d in dirs]
        return None if any(v is None for v in vals) else sum(vals)

    out = {"items": [], "appdata": None, "domains": None, "containers": [], "vms": [], "schedules": schedule_list(cfg)}
    for it in cfg.get("items", []):
        iid = it["id"]
        exists = os.path.isdir(it["path"])
        row = {"key": iid, "kind": "item", "label": it["label"], "sub": it["path"], "item": iid, "enabled": bool(it.get("enabled")) and exists,
               "exists": exists, **eff(iid)}
        if iid in ("appdata", "domains"):
            out[iid] = row
        else:
            out["items"].append(row)
    for iid, cat, prefix, lst in (("appdata", containers, "c:", "containers"), ("domains", vms, "v:", "vms")):
        it = next((i for i in cfg.get("items", []) if i["id"] == iid), None)
        if not it or not os.path.isdir(it["path"]):
            continue
        src_on, there = bool(it.get("enabled")), set(children_of(it))
        kids = there - set(excl.get(iid, []))
        claimed = set()
        for c in cat:
            claimed |= set(c["dirs"])
            dirs, every = [d for d in c["dirs"] if d in kids], [d for d in c["dirs"] if d in there]
            out[lst].append({"key": prefix + c["name"], "kind": "container" if iid == "appdata" else "vm", "item": iid, "label": c["name"],
                             "sub": c.get("image") or c.get("state", ""), "icon": c.get("icon", ""), "state": c.get("state", ""), "dirs": dirs, "all_dirs": every, "other": c.get("other", []),
                             "enabled": src_on and bool(dirs) and (prefix + c["name"]) not in off, "no_data": not c["dirs"],
                             "missing": bool(c["dirs"]) and not every, "size": total(iid, dirs or every), **eff(prefix + c["name"], parent=iid)})
        rest_all = sorted(k for k in there if k not in claimed)
        rest = [k for k in rest_all if k in kids]
        out[lst].append({"key": iid, "kind": "rest", "item": iid, "label": "Weitere Ordner (zu keinem %s gehörig)" % ("Container" if iid == "appdata" else "VM"),
                         "sub": it["path"], "dirs": rest, "all_dirs": rest_all, "enabled": src_on and bool(rest), "no_data": not rest_all, "size": total(iid, rest or rest_all), **eff(iid)})
    return out


def set_enabled(cfg, keys, on, containers, vms, children_of):
    """Schaltet Zeilen der Übersicht ein oder aus. Es ändern sich nur die genannten Zeilen:
    Beim Einschalten wird auch eine frühere Abwahl der Ordner (exclude_dirs) aufgehoben.
    -> {"items", "sources_off", "exclude_dirs"} zum Speichern"""
    ov = overview(cfg, containers, vms, children_of)
    keys = set(keys)
    off = set(cfg.get("sources_off") or [])
    excl = {k: set(v) for k, v in (cfg.get("exclude_dirs") or {}).items()}
    items = [dict(i) for i in cfg.get("items", [])]
    known = {r["key"] for lst in ("items", "containers", "vms") for r in ov[lst]}
    if keys - known:
        raise ValueError("Unbekannte Quelle: %s" % ", ".join(sorted(keys - known)))
    for it in items:
        if it["id"] in keys and it["id"] not in ("appdata", "domains"):
            it["enabled"] = on
    for iid, lst, cat in (("appdata", "containers", containers), ("domains", "vms", vms)):
        picked = [r for r in ov[lst] if r["key"] in keys]
        if not picked:
            continue
        ex = excl.setdefault(iid, set())
        for r in picked:
            if r["kind"] == "rest":
                if not on and not cat:                       # ohne Docker/libvirt gehört scheinbar alles zum Rest
                    raise ValueError("Die Container bzw. VMs sind gerade nicht erreichbar – bitte später noch einmal versuchen.")
                ex.difference_update(r["all_dirs"]) if on else ex.update(r["all_dirs"])
            elif on:
                off.discard(r["key"])
                ex.difference_update(r["all_dirs"])
            else:
                off.add(r["key"])
        if on:
            for it in items:
                if it["id"] == iid:
                    it["enabled"] = True
            for r in ov[lst]:                                # was vorher aus war und nicht gewählt wurde, bleibt aus
                if r["key"] in keys or r["enabled"]:
                    continue
                if r["kind"] == "rest":
                    ex.update(r["all_dirs"])
                elif set(r["all_dirs"]) - ex:
                    off.add(r["key"])
    return {"items": items, "sources_off": sorted(off), "exclude_dirs": {k: sorted(v) for k, v in excl.items() if v}}
