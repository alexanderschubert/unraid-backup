"""Server-Steckbrief: eine ausdruckbare HTML-Seite mit allem, was man für einen Neuaufbau wissen muss."""
import configparser
import glob
import html
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET

import engine

E = html.escape


def _kv(path):
    """Liest eine Unraid-.cfg (key="value") in ein dict."""
    out = {}
    try:
        with open(path, errors="replace") as f:
            for line in f:
                m = re.match(r'^\s*([\w.\-\[\]]+)\s*=\s*"?([^"\n]*)"?\s*$', line)
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def _disks():
    """Platten-Zuordnung aus /var/local/emhttp/disks.ini (nur wenn eingebunden)."""
    p = os.path.join(engine.env("UB_EMHTTP", "/var/local/emhttp"), "disks.ini")
    rows = []
    if not os.path.isfile(p):
        return rows
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(p, encoding="utf-8")
    except configparser.Error:
        return rows
    for sec in cp.sections():
        g = lambda k: cp.get(sec, k, fallback="").strip('"')  # noqa
        if not g("id") and not g("device"):
            continue
        try:
            size = int(g("size") or 0) * 1024
        except ValueError:
            size = 0
        rows.append({"slot": g("name") or sec.strip('"'), "device": g("device"), "id": g("id"),
                     "size": size, "fs": g("fsType"), "type": g("type")})
    return rows


def _plugins(cfgdir):
    out = []
    for p in sorted(glob.glob(os.path.join(cfgdir, "plugins", "*.plg"))):
        name = os.path.basename(p)[:-4]
        ver = ""
        try:
            with open(p, errors="replace") as f:
                head = f.read(4000)
            m = re.search(r'version\s*=\s*"([^"]+)"', head)
            ver = m.group(1) if m else ""
        except OSError:
            pass
        out.append((name, ver))
    return out


def _shares(cfgdir):
    out = []
    for p in sorted(glob.glob(os.path.join(cfgdir, "shares", "*.cfg"))):
        d = _kv(p)
        out.append({"name": os.path.basename(p)[:-4], "cache": d.get("shareUseCache", ""),
                    "pool": d.get("shareCachePool", ""), "alloc": d.get("shareAllocator", ""),
                    "export": d.get("shareExport", ""), "security": d.get("shareSecurity", "")})
    return out


def _containers(cfgdir):
    """Bevorzugt docker inspect; sonst Templates."""
    rows = []
    if engine.which("docker"):
        try:
            ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True, timeout=20).stdout.split()
            if ids:
                raw = subprocess.run(["docker", "inspect"] + ids, capture_output=True, text=True, timeout=40).stdout
                for c in json.loads(raw):
                    ports = []
                    for cport, binds in (c.get("NetworkSettings", {}).get("Ports") or {}).items():
                        for b in binds or []:
                            ports.append("%s → %s" % (b.get("HostPort"), cport))
                    mounts = ["%s → %s" % (m.get("Source"), m.get("Destination")) for m in c.get("Mounts", [])]
                    rows.append({"name": c["Name"].lstrip("/"), "image": c["Config"].get("Image", ""),
                                 "state": c["State"].get("Status", ""), "net": c["HostConfig"].get("NetworkMode", ""),
                                 "ports": ports, "paths": mounts})
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            rows = []
    if rows:
        return rows
    tdir = os.path.join(cfgdir, "plugins", "dockerMan", "templates-user")
    for p in sorted(glob.glob(os.path.join(tdir, "*.xml"))):
        try:
            root = ET.parse(p).getroot()
        except (ET.ParseError, OSError):
            continue
        ports, paths = [], []
        for c in root.iter("Config"):
            typ, tgt, val = c.get("Type", ""), c.get("Target", ""), (c.text or c.get("Default", "")).strip()
            if typ == "Port":
                ports.append("%s → %s" % (val, tgt))
            elif typ == "Path":
                paths.append("%s → %s" % (val, tgt))
        rows.append({"name": (root.findtext("Name") or os.path.basename(p)[:-4]), "image": root.findtext("Repository") or "",
                     "state": "", "net": root.findtext("Network") or "", "ports": ports, "paths": paths})
    return rows


def _vms():
    out = []
    if not engine.which("virsh"):
        return out
    try:
        names = [n for n in subprocess.run(["virsh", "-q", "list", "--all", "--name"], capture_output=True,
                                           text=True, timeout=20).stdout.split("\n") if n.strip()]
        for n in names:
            xml = subprocess.run(["virsh", "dumpxml", n], capture_output=True, text=True, timeout=20).stdout
            r = ET.fromstring(xml)
            mem = int(r.findtext("memory") or 0) // 1024
            disks = [d.find("source").get("file") for d in r.iter("disk")
                     if d.find("source") is not None and d.find("source").get("file")]
            out.append({"name": n, "vcpu": r.findtext("vcpu") or "", "mem": mem, "disks": disks})
    except (OSError, ET.ParseError, ValueError, subprocess.TimeoutExpired):
        pass
    return out


def collect(manifest):
    cfgdir = os.path.join(engine.BOOT, "config")
    net = _kv(os.path.join(cfgdir, "network.cfg"))
    ident = _kv(os.path.join(cfgdir, "ident.cfg"))
    keys = [os.path.basename(k) for k in glob.glob(os.path.join(cfgdir, "*.key"))]
    return {"ident": ident, "net": net, "keys": keys, "disks": _disks(), "shares": _shares(cfgdir),
            "plugins": _plugins(cfgdir), "containers": _containers(cfgdir), "vms": _vms(), "manifest": manifest}


def _table(head, rows):
    if not rows:
        return '<p class="m">–</p>'
    th = "".join("<th>%s</th>" % E(h) for h in head)
    tr = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (th, tr)


def render(data):
    m = data["manifest"]
    ident, net = data["ident"], data["net"]
    h = ["<!doctype html><html lang='de'><head><meta charset='utf-8'><title>Server-Steckbrief %s</title>" % E(m.get("host", ""))]
    h.append("""<style>
    html{background:#fff;color-scheme:light}
    body{font:15px/1.5 system-ui,sans-serif;max-width:980px;margin:0 auto;padding:32px 20px;color:#161a22;background:#fff}
    h1{margin:0 0 4px} h2{margin:30px 0 8px;border-bottom:2px solid #f26b2d;padding-bottom:4px;font-size:18px}
    table{border-collapse:collapse;width:100%;font-size:13.5px} th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #e3e6ed;vertical-align:top}
    th{background:#f3f4f8;font-size:12px;text-transform:uppercase;letter-spacing:.05em} .m{color:#667085}
    code{background:#f3f4f8;padding:1px 5px;border-radius:5px;font-size:12.5px} .kv td:first-child{width:220px;color:#667085}
    @media print{body{margin:0}h2{break-after:avoid}tr{break-inside:avoid}}</style></head><body>""")
    h.append("<h1>Server-Steckbrief: %s</h1><p class='m'>Erstellt am %s · Unraid %s · automatisch mit jedem Backup</p>" % (
        E(m.get("host", "")), E(m.get("created", "")), E(m.get("unraid_version") or "?")))

    kv = [("Servername", ident.get("NAME", m.get("host", ""))), ("Beschreibung", ident.get("COMMENT", "")),
          ("Zeitzone", ident.get("timeZone", "")), ("Lizenzdatei", ", ".join(data["keys"]) or "nicht gefunden"),
          ("IP-Adresse(n)", ", ".join(v for k, v in net.items() if k.startswith("IPADDR") and v) or "DHCP"),
          ("Gateway", ", ".join(v for k, v in net.items() if k.startswith("GATEWAY") and v)),
          ("DNS", ", ".join(v for k, v in net.items() if k.startswith("DNS_SERVER") and v)),
          ("Netzwerk-Brücke", net.get("BRIDGING", ""))]
    h.append("<h2>Allgemein</h2><table class='kv'><tbody>%s</tbody></table>" % "".join(
        "<tr><td>%s</td><td>%s</td></tr>" % (E(k), E(v)) for k, v in kv if v))

    h.append("<h2>Platten</h2>" + (_table(["Slot", "Gerät", "Modell/Seriennummer", "Größe", "Dateisystem"],
             [[E(d["slot"]), E(d["device"]), E(d["id"]), E(engine.human(d["size"])) if d["size"] else "", E(d["fs"])]
              for d in data["disks"]]) if data["disks"] else
             "<p class='m'>Nicht verfügbar. Zum Aufnehmen <code>/var/local/emhttp</code> schreibgeschützt in den Container einbinden.</p>"))
    h.append("<h2>Freigaben (Shares)</h2>" + _table(["Share", "Cache", "Pool", "Zuweisung", "Export", "Sicherheit"],
             [[E(s["name"]), E(s["cache"]), E(s["pool"]), E(s["alloc"]), E(s["export"]), E(s["security"])] for s in data["shares"]]))
    h.append("<h2>Docker-Container</h2>" + _table(["Name", "Image", "Netzwerk", "Ports (Host → Container)", "Pfade (Host → Container)"],
             [[E(c["name"]), E(c["image"]), E(c["net"]), "<br>".join(E(p) for p in c["ports"]),
               "<br>".join("<code>%s</code>" % E(p) for p in c["paths"])] for c in data["containers"]]))
    h.append("<h2>Virtuelle Maschinen</h2>" + _table(["Name", "vCPUs", "RAM", "Disks"],
             [[E(v["name"]), E(v["vcpu"]), "%s MB" % v["mem"], "<br>".join("<code>%s</code>" % E(d) for d in v["disks"])]
              for v in data["vms"]]))
    h.append("<h2>Plugins</h2>" + _table(["Plugin", "Version"], [[E(n), E(v)] for n, v in data["plugins"]]))
    h.append("<h2>Inhalt dieses Backups</h2>" + _table(["Quelle", "Pfad", "Größe", "Nur enthalten"],
             [[E(i["label"]), "<code>%s</code>" % E(i["source"]), E(engine.human(i.get("bytes_stored", 0))),
               E(", ".join(i.get("include", []))) or "alles"] for i in m.get("items", [])]))
    h.append("</body></html>")
    return "\n".join(h)


def generate(manifest, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(render(collect(manifest)))
