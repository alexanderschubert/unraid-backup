"""Backup-Ziele: Ordner/Laufwerk, SMB-/NFS-Freigabe (später S3, SFTP, Cloud). Jedes Ziel enthält ein eigenes restic-Repository."""
import os
import re
import subprocess

import engine
import netmount

REPO_DIR = "unraid-backup-restic"
MOUNT_ROOT = engine.env("UB_MOUNT_ROOT", "/mnt/ub")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
KINDS = {"folder": "Ordner / Laufwerk", "smb": "Netzwerk-Freigabe (SMB)", "nfs": "Netzwerk-Freigabe (NFS)"}
SECRETS = ("password",)


def from_legacy(cfg):
    """Altes Einzelziel (destination/share) -> erstes Ziel "Standard"."""
    sh = cfg.get("share") or {}
    if sh.get("enabled") and sh.get("host") and sh.get("share"):
        return [{"id": "standard", "name": "Standard", "kind": sh.get("type", "smb"), "enabled": True,
                 "host": sh["host"], "share": sh["share"], "subpath": sh.get("subpath", ""),
                 "user": sh.get("user", ""), "password": sh.get("password", ""), "smb_version": sh.get("smb_version", "")}]
    dest = cfg.get("destination")
    if dest:
        return [{"id": "standard", "name": "Standard", "kind": "folder", "enabled": True, "path": dest}]
    return []


def sanitize(t, old=None):
    """Prüft ein Ziel aus der GUI. Leere Geheimnisse übernehmen den gespeicherten Wert."""
    old = old or {}
    kind = t.get("kind")
    if kind not in KINDS:
        raise ValueError("Unbekannte Zielart")
    tid = str(t.get("id", "")).lower()
    if not ID_RE.match(tid):
        raise ValueError("Ungültige Ziel-ID")
    name = str(t.get("name", "")).strip()[:40] or KINDS[kind]
    out = {"id": tid, "name": name, "kind": kind, "enabled": bool(t.get("enabled", True))}
    if kind == "folder":
        p = os.path.normpath(str(t.get("path", "")).strip() or "/")
        if not p.startswith("/") or p == "/" or ".." in p.split("/"):
            raise ValueError("Bitte einen absoluten Ordner angeben (nicht „/“).")
        out["path"] = p
    else:
        host, share = str(t.get("host", "")).strip(), str(t.get("share", "")).strip()
        netmount.validate_share({"type": kind, "host": host, "share": share})
        sub = "/".join(x for x in str(t.get("subpath", "")).split("/") if x and x != ".")
        if ".." in sub.split("/"):
            raise ValueError("Unterordner darf kein „..“ enthalten")
        out.update({"host": host, "share": share, "subpath": sub, "user": str(t.get("user", "")).strip(),
                    "password": t["password"] if t.get("password") else old.get("password", ""),
                    "smb_version": t.get("smb_version") if t.get("smb_version") in ("", "1.0", "2.0", "2.1", "3.0", "3.1.1") else ""})
    return out


def public(t):
    out = dict(t)
    for k in SECRETS:
        if k in out:
            out["has_" + k] = bool(out.pop(k))
    return out


def new_id(existing, name):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:16] or "ziel"
    tid, n = base, 2
    while tid in existing:
        tid = "%s-%d" % (base, n)
        n += 1
    return tid


def base_path(t):
    """Verzeichnis, in dem das Repository liegt (bindet Freigaben bei Bedarf ein)."""
    if t["kind"] == "folder":
        return t["path"]
    mp = os.path.join(MOUNT_ROOT, "t-" + t["id"])
    src = netmount.share_source({"type": t["kind"], "host": t["host"], "share": t["share"]})
    cur = netmount.mounted_source(mp)
    if cur != src:
        if cur:
            subprocess.run(["umount", mp], capture_output=True)
        netmount.mount_network(t["kind"], t["host"], t["share"], mp, t.get("user", ""), t.get("password", ""), t.get("smb_version", ""))
    return os.path.join(mp, t["subpath"]) if t.get("subpath") else mp


def repo_dir(t, create=False):
    base = base_path(t)
    if create:
        os.makedirs(base, exist_ok=True)
    return os.path.join(base, REPO_DIR)


def describe(t):
    if t["kind"] == "folder":
        return t["path"]
    return netmount.share_source({"type": t["kind"], "host": t["host"], "share": t["share"]}) + ("/" + t["subpath"] if t.get("subpath") else "")
