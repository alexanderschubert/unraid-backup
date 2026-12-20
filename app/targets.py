"""Backup-Ziele: Ordner/Laufwerk, SMB-/NFS-Freigabe (später S3, SFTP, Cloud). Jedes Ziel enthält ein eigenes restic-Repository."""
import os
import re
import shutil
import subprocess

import engine
import netmount

REPO_DIR = "unraid-backup-restic"
MOUNT_ROOT = engine.env("UB_MOUNT_ROOT", "/mnt/ub")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
KINDS = {"folder": "Ordner / Laufwerk", "smb": "Netzwerk-Freigabe (SMB)", "nfs": "Netzwerk-Freigabe (NFS)",
         "sftp": "SFTP-Server", "s3": "S3-Speicher"}
LOCAL = ("folder", "smb", "nfs")           # Ziele, die als Verzeichnis erreichbar sind
SECRETS = ("password", "secret_key", "key", "repo_password")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
BUCKET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,62}$")
HOSTKEY_RE = re.compile(r"^\S+ (ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/=]+$")


def _clean_path(p, what, allow_abs=True):
    p = "/".join(x for x in str(p or "").strip().split("/") if x and x != ".")
    if ".." in p.split("/"):
        raise ValueError("%s darf kein „..“ enthalten" % what)
    if not re.match(r"^[A-Za-z0-9._ +@=,:-]*(/[A-Za-z0-9._ +@=,:-]+)*$", p):
        raise ValueError("%s enthält ungültige Zeichen" % what)
    return p


def from_legacy(cfg):
    """Altes Einzelziel (destination/share) -> erstes Ziel "Standard". Im Rescue-System gibt es kein Vorgabeziel."""
    if engine.env("UB_MODE", "docker") == "rescue":
        return []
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
    rp = str(t.get("repo_password") or old.get("repo_password") or "")
    if rp:
        if len(rp) > 200 or "\n" in rp:
            raise ValueError("Ungültiges Repository-Passwort")
        out["repo_password"] = rp          # nur nötig, wenn dort schon ein Repository mit anderem Passwort liegt
    if kind == "folder":
        p = os.path.normpath(str(t.get("path", "")).strip() or "/")
        if not p.startswith("/") or p == "/" or ".." in p.split("/"):
            raise ValueError("Bitte einen absoluten Ordner angeben (nicht „/“).")
        out["path"] = p
    elif kind == "s3":
        ep = str(t.get("endpoint", "")).strip() or "s3.amazonaws.com"
        if not HOSTNAME_RE.match(ep.split(":")[0]) or not re.match(r"^[A-Za-z0-9.-]+(:\d{1,5})?$", ep):
            raise ValueError("Ungültiger S3-Server (z. B. s3.eu-central-003.backblazeb2.com)")
        bucket = str(t.get("bucket", "")).strip()
        if not BUCKET_RE.match(bucket):
            raise ValueError("Ungültiger Bucket-Name")
        ak = str(t.get("access_key", "")).strip()
        if not re.match(r"^[A-Za-z0-9/+=_.-]{3,128}$", ak):
            raise ValueError("Zugriffsschlüssel (Access Key) fehlt oder ist ungültig")
        sk = str(t.get("secret_key", "")).strip() or old.get("secret_key", "")
        if not sk or not re.match(r"^[A-Za-z0-9/+=_.-]{3,200}$", sk):
            raise ValueError("Geheimer Schlüssel (Secret Key) fehlt oder ist ungültig")
        region = str(t.get("region", "")).strip()
        if region and not re.match(r"^[A-Za-z0-9-]{2,30}$", region):
            raise ValueError("Ungültige Region")
        out.update({"endpoint": ep, "bucket": bucket, "prefix": _clean_path(t.get("prefix", "unraid-backup"), "Präfix"),
                    "region": region, "https": bool(t.get("https", True)), "access_key": ak, "secret_key": sk})
    elif kind == "sftp":
        host = str(t.get("host", "")).strip()
        if not netmount.HOST_RE.match(host):
            raise ValueError("Ungültiger Server (IP oder Name)")
        port = t.get("port")
        try:
            port = 22 if port in (None, "") else int(port)
        except (TypeError, ValueError):
            raise ValueError("Ungültiger Port")
        if not 1 <= port <= 65535:
            raise ValueError("Ungültiger Port")
        user = str(t.get("user", "")).strip()
        if not re.match(r"^[A-Za-z0-9._@-]{1,64}$", user):
            raise ValueError("Benutzername fehlt oder ist ungültig")
        auth = "key" if t.get("auth") == "key" else "password"
        pw = (t.get("password") or old.get("password") or "") if auth == "password" else ""
        key = (t.get("key") or old.get("key") or "") if auth == "key" else ""
        if auth == "password" and not pw:
            raise ValueError("Passwort fehlt")
        if auth == "key":
            if "PRIVATE KEY" not in key or len(key) > 20000:
                raise ValueError("Bitte den privaten SSH-Schlüssel (ohne Passphrase) einfügen")
            if "ENCRYPTED" in key.split("\n", 2)[0] or "Proc-Type: 4,ENCRYPTED" in key:
                raise ValueError("Der Schlüssel darf keine Passphrase haben (für automatische Backups)")
            key = key.strip().replace("\r", "") + "\n"
        hk = [l.strip() for l in str(t.get("host_key", "")).splitlines() if l.strip()]
        if not hk or any(not HOSTKEY_RE.match(l) for l in hk):
            raise ValueError("Der Server-Fingerabdruck muss zuerst geprüft und bestätigt werden („Server prüfen“).")
        path = str(t.get("path", "")).strip()
        lead = "/" if path.startswith("/") else ""
        out.update({"host": host, "port": port, "user": user, "auth": auth, "password": pw, "key": key,
                    "host_key": "\n".join(hk), "path": lead + _clean_path(path or "unraid-backup", "Pfad")})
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
    if t["kind"] == "s3":
        return "s3://%s/%s%s" % (t["endpoint"], t["bucket"], ("/" + t["prefix"]) if t.get("prefix") else "")
    if t["kind"] == "sftp":
        return "sftp://%s@%s%s/%s" % (t["user"], t["host"], (":%d" % t["port"]) if t.get("port", 22) != 22 else "", t["path"].lstrip("/"))
    return netmount.share_source({"type": t["kind"], "host": t["host"], "share": t["share"]}) + ("/" + t["subpath"] if t.get("subpath") else "")


# --------------------------------------------------------------------------
# Repository-Beschreibung für restic (URL, Umgebung)
# --------------------------------------------------------------------------
def _obscure(pw):
    r = subprocess.run(["rclone", "obscure", "-"], input=pw, capture_output=True, text=True, timeout=20)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError("rclone obscure fehlgeschlagen")
    return r.stdout.strip()


def repo_spec(t, config_dir, create=False):
    """-> (url, env). Bindet Freigaben bei Bedarf ein; legt bei create=True Ordner an."""
    k = t["kind"]
    if k in LOCAL:
        return repo_dir(t, create=create), {}
    if k == "s3":
        url = "s3:%s://%s/%s%s" % ("https" if t.get("https", True) else "http", t["endpoint"], t["bucket"],
                                    ("/" + t["prefix"]) if t.get("prefix") else "")
        env = {"AWS_ACCESS_KEY_ID": t["access_key"], "AWS_SECRET_ACCESS_KEY": t["secret_key"]}
        if t.get("region"):
            env["AWS_DEFAULT_REGION"] = t["region"]
        return url, env
    if k == "sftp":
        if not shutil.which("rclone"):
            raise RuntimeError("rclone ist nicht installiert")
        kh_dir = os.path.join(config_dir, "known_hosts")
        os.makedirs(kh_dir, mode=0o700, exist_ok=True)
        kh = os.path.join(kh_dir, t["id"])
        with open(kh, "w") as f:
            f.write(t["host_key"] + "\n")
        name = "UBSFTP"
        env = {"RCLONE_CONFIG_%s_TYPE" % name: "sftp", "RCLONE_CONFIG_%s_HOST" % name: t["host"],
               "RCLONE_CONFIG_%s_PORT" % name: str(t.get("port", 22)), "RCLONE_CONFIG_%s_USER" % name: t["user"],
               "RCLONE_CONFIG_%s_KNOWN_HOSTS_FILE" % name: kh}
        if t.get("auth") == "key":
            kd = os.path.join(config_dir, "keys")
            os.makedirs(kd, mode=0o700, exist_ok=True)
            kp = os.path.join(kd, t["id"])
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(t["key"])
            env["RCLONE_CONFIG_%s_KEY_FILE" % name] = kp
        else:
            env["RCLONE_CONFIG_%s_PASS" % name] = _obscure(t["password"])
        path = (t["path"].rstrip("/") + "/" if t["path"].strip("/") else ("/" if t["path"].startswith("/") else "")) + REPO_DIR
        return "rclone:%s:%s" % (name, path), env
    raise RuntimeError("Unbekannte Zielart")


def scan_host_key(host, port=22):
    """Holt die öffentlichen Host-Schlüssel eines SFTP-Servers -> [{type, fingerprint, line}]. Der Nutzer bestätigt den Fingerabdruck."""
    if not netmount.HOST_RE.match(host) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Ungültiger Server oder Port")
    if not shutil.which("ssh-keyscan"):
        raise RuntimeError("ssh-keyscan ist nicht installiert")
    r = subprocess.run(["ssh-keyscan", "-T", "10", "-p", str(port), host], capture_output=True, text=True, timeout=30)
    lines = [l.strip() for l in r.stdout.splitlines() if l.strip() and not l.startswith("#")]
    out = []
    for l in lines:
        if not HOSTKEY_RE.match(l):
            continue
        fp = subprocess.run(["ssh-keygen", "-lf", "-"], input=l + "\n", capture_output=True, text=True, timeout=10).stdout.strip()
        parts = fp.split()
        out.append({"type": l.split()[1], "fingerprint": parts[1] if len(parts) > 1 else fp, "line": l})
    if not out:
        raise RuntimeError("Der Server hat keinen Host-Schlüssel geliefert (erreichbar? Port richtig?)")
    order = {"ssh-ed25519": 0, "ecdsa-sha2-nistp256": 1, "ecdsa-sha2-nistp384": 2, "ecdsa-sha2-nistp521": 3, "ssh-rsa": 4}
    out.sort(key=lambda x: order.get(x["type"], 9))
    return out
