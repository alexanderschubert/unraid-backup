"""Netzwerk-Freigaben (SMB/NFS) einbinden."""
import os
import re
import subprocess
import tempfile


HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_share(s):
    if not HOST_RE.match(s["host"]):
        raise ValueError("Ungültiger Server (IP oder Name)")
    if s["type"] == "smb" and not re.match(r"^[A-Za-z0-9._ $-]+$", s["share"]):
        raise ValueError("Ungültiger Freigabename")
    if s["type"] == "nfs" and not re.match(r"^/[A-Za-z0-9._/-]*$", s["share"]):
        raise ValueError("NFS-Export muss mit / beginnen, z. B. /mnt/user/backups")


def share_source(s):
    return "//%s/%s" % (s["host"], s["share"]) if s["type"] == "smb" else "%s:%s" % (s["host"], s["share"])


def mounted_source(mp):
    try:
        with open("/proc/mounts") as f:
            for line in f:
                p = line.split()
                if len(p) > 1 and p[1] == mp:
                    return p[0].replace("\\040", " ")
    except OSError:
        pass
    return None


def mount_network(kind, host, share, mp, user="", password="", vers=""):
    os.makedirs(mp, exist_ok=True)
    creds = None
    if kind == "smb":
        creds = tempfile.NamedTemporaryFile("w", delete=False)
        os.chmod(creds.name, 0o600)
        if user:
            creds.write("username=%s\npassword=%s\n" % (user, password))
        else:
            creds.write("username=guest\npassword=\n")
        creds.close()
        opts = "credentials=%s,iocharset=utf8" % creds.name + ("" if user else ",guest")
        if vers:
            opts += ",vers=" + vers
        cmd = ["mount", "-t", "cifs", "//%s/%s" % (host, share), mp, "-o", opts]
    else:
        cmd = ["mount", "-t", "nfs", "-o", "nolock", "%s:%s" % (host, share), mp]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Zeitüberschreitung – Server nicht erreichbar?")
    except FileNotFoundError:
        raise RuntimeError("mount ist nicht verfügbar (Container braucht --cap-add=SYS_ADMIN und cifs-utils/nfs-utils)")
    finally:
        if creds:
            os.unlink(creds.name)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        if "operation not permitted" in msg.lower() or "permission denied" in msg.lower() and kind == "smb" and not user:
            msg += " – Zugriff verweigert: Benutzer/Passwort prüfen bzw. Container mit --cap-add=SYS_ADMIN starten."
        raise RuntimeError(msg or "mount fehlgeschlagen")
