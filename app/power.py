"""Rescue-System sauber neu starten oder ausschalten: Laufwerke lösen, Daten fertig schreiben, dann der Befehl."""
import re
import shutil
import subprocess
import threading

ACTIONS = {"reboot": "reboot", "poweroff": "poweroff"}
NETWORK = ("cifs", "smb3", "nfs", "nfs4")
SYNC_TIMEOUT = 900                      # langsame Sticks brauchen nach einem großen Restore mehrere Minuten


def _run(cmd, timeout):
    """-> Exit-Code, None bei Zeitüberschreitung"""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return None


def own_mounts(root, table="/proc/self/mounts"):
    """Eigene Mounts unterhalb von `root`, tiefste zuerst -> [(Pfad, Dateisystem)]"""
    out = []
    with open(table, encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            p = line.split()
            if len(p) < 3:
                continue
            mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), p[1])
            if mp.startswith(root.rstrip("/") + "/"):
                out.append((mp, p[2]))
    return sorted(out, key=lambda m: m[0].count("/"), reverse=True)


def prepare(root, run=_run, table="/proc/self/mounts"):
    """Löst eigene Mounts und wartet, bis alles geschrieben ist. Ein nicht antwortender Server hält das nicht auf."""
    for mp, fs in own_mounts(root, table):
        if fs in NETWORK:
            if run(["umount", mp], 20) != 0:
                run(["umount", "-l", mp], 10)
        else:
            run(["umount", mp], SYNC_TIMEOUT)      # noch belegt: `sync` unten schreibt trotzdem alles
    if run(["sync"], SYNC_TIMEOUT) != 0:
        raise RuntimeError("Die Daten konnten nicht fertig geschrieben werden. Bitte noch einmal versuchen.")


def execute(action, delay=1.5, popen=subprocess.Popen, which=shutil.which):
    """Startet den Befehl kurz verzögert, damit die Antwort noch beim Browser ankommt."""
    cmd = which(ACTIONS[action]) or which(ACTIONS[action], path="/sbin:/usr/sbin:/bin:/usr/bin")
    if not cmd:
        raise RuntimeError("Der Befehl „%s“ fehlt auf diesem System." % ACTIONS[action])
    t = threading.Timer(delay, lambda: popen([cmd]))
    t.daemon = True
    t.start()
    return t
