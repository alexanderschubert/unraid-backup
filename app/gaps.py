"""Lücken: Was wird nicht (mehr) automatisch gesichert?

Gründe:  off       ausgeschaltet (Container, VM, weitere Ordner, Unraid-Boot)
         manual    eingeschaltet, aber ohne aktiven Zeitplan
         stale     der letzte geplante Lauf hat diese Quelle nicht gesichert
         target    Ziel nicht erreichbar, Stand unbekannt
         schedule  überhaupt kein Zeitplan aktiv
„off“, „manual“ und „schedule“ lassen sich als gewollt abhaken; das gilt, bis die Quelle wieder automatisch gesichert wird.

Gemerkt wird in gaps.json: ok (abgehakt), since (seit wann eine Quelle in ihrem Zeitplan ist), sent/sent_at/checked (Benachrichtigung).
"""
import datetime
import json
import os
import threading

import engine
import plans

GRACE = datetime.timedelta(hours=4)          # so lange darf ein geplanter Lauf dauern, bevor er als ausgeblieben gilt
CHECK_HOUR = 9                               # Benachrichtigung nicht nachts
REMIND = datetime.timedelta(days=7)
ACKABLE = ("off", "manual", "schedule")
NO_SCHEDULE = "s:none"
_lock = threading.Lock()


def _load(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, d):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _dt(s):
    try:
        return datetime.datetime.fromisoformat(engine.iso_local(s)) if s else None
    except ValueError:
        return None


def prev_due(sched, now):
    """Letzter geplanter Zeitpunkt vor `now` (mit Zeitzone) oder None."""
    hh, mm = map(int, sched["time"].split(":"))
    for back in range(8):
        d = (now.replace(tzinfo=None) - datetime.timedelta(days=back)).replace(hour=hh, minute=mm, second=0, microsecond=0).astimezone()
        if d <= now and d.weekday() in sched["days"]:
            return d
    return None


def last_of(row, last):
    """Letzte Sicherung einer Zeile. Neue, noch nie gesicherte Ordner zählen nicht, solange andere der Zeile gesichert sind."""
    full = (last["full"].get(row["item"]) or {}).get("time")
    if row["kind"] == "item":
        times = [v["time"] for k, v in last["dirs"].items() if k.startswith(row["item"] + "/")] + [full]
        times = [t for t in map(_dt, times) if t]
        return max(times) if times else None
    per = []
    for d in row["dirs"]:
        t = [x for x in map(_dt, ((last["dirs"].get(row["item"] + "/" + d) or {}).get("time"), full)) if x]
        if t:
            per.append(max(t))
    return min(per) if per else None


def find(cfg, ov, last, errors, since, now):
    """-> (Lücken, neues since). Rein rechnerisch, ohne Dateien."""
    if not any(t.get("enabled", True) for t in cfg.get("targets", [])):
        return [], {}
    active = {s["id"]: s for s in ov["schedules"] if s["enabled"] and s["days"]}
    if not active:
        return [{"key": NO_SCHEDULE, "label": "Kein Zeitplan aktiv", "reason": "schedule", "last": None}], {}
    out, new_since = [], {}
    names = {t["id"]: t["name"] for t in cfg.get("targets", [])}
    for tid in errors:
        out.append({"key": "t:" + tid, "label": names.get(tid, tid), "reason": "target", "last": None})
    for r in ov["items"] + ov["containers"] + ov["vms"]:
        if r.get("no_data") or r.get("missing"):
            continue
        label = r["label"]
        if r["kind"] == "rest":
            if not r["all_dirs"]:
                continue
            label = "Weitere Ordner in %s" % r["item"]
        when = last_of(r, last)
        gap = {"key": r["key"], "label": label, "last": when.isoformat(timespec="seconds") if when else None}
        if not r["enabled"]:
            if r["kind"] != "item" or r["key"] == "flash":        # andere Quellen (docker.img, eigene Ordner) sind ausgeschaltet normal
                out.append(dict(gap, reason="off"))
            continue
        if r["schedule"] not in active:
            out.append(dict(gap, reason="manual"))
            continue
        old = since.get(r["key"]) or {}
        begun = old.get("at") if old.get("schedule") == r["schedule"] else None
        begun = begun or now.isoformat(timespec="seconds")
        new_since[r["key"]] = {"schedule": r["schedule"], "at": begun}
        due = prev_due(active[r["schedule"]], now - GRACE)
        if due and max(x for x in (when, _dt(begun)) if x) < due and not errors:
            out.append(dict(gap, reason="stale"))
    return out, new_since


def report(path, cfg, ov, last, errors, now=None):
    """Offene Lücken (ohne abgehakte); hält since und ok in der Datei aktuell."""
    now = now or datetime.datetime.now().astimezone()
    with _lock:
        d = _load(path)
        found, since = find(cfg, ov, last, errors, d.get("since") or {}, now)
        ackable = {g["key"] for g in found if g["reason"] in ACKABLE}
        # Haken verfallen, sobald die Quelle wieder automatisch läuft; ohne aktiven Zeitplan ist das nicht zu beurteilen
        ok = set(d.get("ok") or [])
        ok = {k for k in ok if k not in since and (k != NO_SCHEDULE or k in ackable)}
        if sorted(ok) != sorted(d.get("ok") or []) or since != (d.get("since") or {}):
            d["ok"], d["since"] = sorted(ok), since
            _save(path, d)
    return [g for g in found if not (g["reason"] in ACKABLE and g["key"] in ok)]


def acknowledge(path, keys, ok=True):
    with _lock:
        d = _load(path)
        cur = set(d.get("ok") or [])
        cur = cur | set(keys) if ok else cur - set(keys)
        d["ok"] = sorted(cur)[:1000]
        _save(path, d)


TEXT = {"off": "Wird nicht gesichert", "manual": "Nur manuell, kein Zeitplan", "stale": "Beim letzten geplanten Lauf nicht gesichert",
        "target": "Ziel nicht erreichbar", "schedule": "Es ist kein automatischer Zeitplan aktiv"}


def message(gaps):
    lines = []
    for reason in ("target", "stale", "schedule", "off", "manual"):
        names = [g["label"] for g in gaps if g["reason"] == reason]
        if reason == "schedule" and names:
            lines.append(TEXT[reason] + ".")
        elif names:
            more = " und %d weitere" % (len(names) - 12) if len(names) > 12 else ""
            lines.append("%s: %s%s" % (TEXT[reason], ", ".join(names[:12]), more))
    return "\n".join(lines)


def check_due(path, now):
    return now.hour >= CHECK_HOUR and _load(path).get("checked") != now.date().isoformat()


def daily(path, gaps, send, now):
    """Einmal täglich: benachrichtigt bei neuen Lücken, bei unveränderten höchstens einmal pro Woche.
    send(text) -> True, wenn mindestens ein Kanal erreicht wurde. -> wurde gesendet"""
    with _lock:
        d = _load(path)
    cur = {g["key"]: g["reason"] for g in gaps}
    sent, at = d.get("sent") or {}, _dt(d.get("sent_at"))
    fresh = any(sent.get(k) != r for k, r in cur.items())
    done = bool(cur) and (fresh or not at or now - at >= REMIND) and bool(send(message(gaps)))
    with _lock:
        d = _load(path)
        d["checked"] = now.date().isoformat()
        if done:
            d["sent"], d["sent_at"] = cur, now.isoformat(timespec="seconds")
        else:
            d["sent"] = {k: r for k, r in sent.items() if cur.get(k) == r}      # Behobenes vergessen, damit es erneut gemeldet wird
        _save(path, d)
    return done
