"""Container-/VM-Katalog, Abwahl-Speicher und Boot-Erkennung:  python3 tests/test_sources.py"""
import json, os, sys, tempfile
root = tempfile.mkdtemp(prefix="ubsrc-")
app, dom, cfgd = [os.path.join(root, d) for d in ("appdata", "domains", "cfg")]
os.environ.update(UB_APPDATA=app, UB_DOMAINS=dom, UB_CONFIG_DIR=cfgd, UB_BOOT=os.path.join(root, "boot"), UB_DEST=os.path.join(root, "dest"))
for d in ("plex", "sonarr", "immich", "immich-db", "altlast", "cache-x"): os.makedirs(os.path.join(app, d))
for d in ("Windows 11", "HAOS", "alt"): os.makedirs(os.path.join(dom, d))
os.makedirs(cfgd)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, server

fake = os.path.join(root, "bin"); os.makedirs(fake)
inspect = [
  {"Id": "a1" * 32, "Name": "/plex", "Config": {"Image": "linuxserver/plex"}, "State": {"Status": "running"},
   "Mounts": [{"Type": "bind", "Source": "/mnt/user/appdata/plex", "Destination": "/config"}, {"Type": "bind", "Source": "/mnt/user/Media", "Destination": "/media"},
              {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/x"}]},
  {"Id": "b2" * 32, "Name": "/immich_server", "Config": {"Image": "immich-server"}, "State": {"Status": "running"},
   "Mounts": [{"Type": "bind", "Source": "/mnt/cache/appdata/immich/upload", "Destination": "/u"}, {"Type": "volume", "Source": "/var/lib/docker/volumes/x", "Destination": "/v"}]},
  {"Id": "c3" * 32, "Name": "/immich_postgres", "Config": {"Image": "postgres:16"}, "State": {"Status": "exited"},
   "Mounts": [{"Type": "bind", "Source": "/mnt/user/appdata/immich-db", "Destination": "/d"}, {"Type": "bind", "Source": "/mnt/user/appdata/immich", "Destination": "/shared"}]},
  {"Id": "d4" * 32, "Name": "/nur-share", "Config": {"Image": "tool"}, "State": {"Status": "running"}, "Mounts": [{"Type": "bind", "Source": "/mnt/user/Fotos", "Destination": "/f"}]},
  {"Id": "e5" * 32, "Name": "/unraid-backup-dev", "Config": {"Image": "ub"}, "State": {"Status": "running"}, "Mounts": [{"Type": "bind", "Source": "/mnt/user/appdata/unraid-backup-dev", "Destination": "/config"}]}]
open(fake + "/docker", "w").write("""#!/bin/sh
if [ "$1" = "ps" ]; then printf 'plex\\nimmich_server\\nimmich_postgres\\nnur-share\\nunraid-backup-dev\\n'; exit 0; fi
if [ "$1" = "inspect" ]; then cat <<'JSON'
%s
JSON
exit 0; fi
""" % json.dumps(inspect))
open(fake + "/virsh", "w").write("""#!/bin/sh
case "$*" in
 "-q list --all --name") printf 'Windows 11\\nHAOS\\n';;
 "-q domstate Windows 11") echo running;;
 "-q domstate HAOS") echo "shut off";;
 "-q domblklist Windows 11 --details") printf 'file disk vda /mnt/user/domains/Windows 11/vdisk1.img\\nfile cdrom sda /mnt/user/isos/win.iso\\n';;
 "-q domblklist HAOS --details") printf 'file disk vda /mnt/disk2/domains/HAOS/haos.qcow2\\n';;
esac
""")
for f in ("docker", "virsh"): os.chmod(os.path.join(fake, f), 0o755)
os.environ["PATH"] = fake + ":" + os.environ["PATH"]
engine._self_container_ids = lambda: {"e5" * 6}      # der eigene Container wird nicht aufgelistet

cats = {c["name"]: c for c in engine.containers_catalog()}
assert sorted(cats) == ["immich_postgres", "immich_server", "nur-share", "plex"], sorted(cats)
assert cats["plex"]["dirs"] == ["plex"] and cats["plex"]["other"] == ["/mnt/user/Media"], cats["plex"]
assert cats["immich_server"]["dirs"] == ["immich"]                      # auch /mnt/cache/appdata/...
assert cats["immich_postgres"]["dirs"] == ["immich", "immich-db"] and cats["immich_postgres"]["state"] == "exited"
assert cats["nur-share"]["dirs"] == [] and cats["nur-share"]["other"] == ["/mnt/user/Fotos"]
vms = {v["name"]: v for v in engine.vms_catalog()}
assert vms["Windows 11"]["dirs"] == ["Windows 11"] and vms["Windows 11"]["other"] == [] and vms["Windows 11"]["state"] == "running", vms["Windows 11"]
assert vms["HAOS"]["dirs"] == ["HAOS"] and vms["HAOS"]["state"] == "shut off"          # /mnt/disk2/domains/... zählt auch

# Abwahl speichern -> Auswahl der Unterordner (neue Ordner sind automatisch dabei)
cfg = server.sanitize_config({"exclude_dirs": {"appdata": ["cache-x", "plex", "../x", "a/b", ""], "domains": [], "evil key!": ["x"]}})
assert cfg["exclude_dirs"] == {"appdata": ["cache-x", "plex"]}, cfg["exclude_dirs"]
server.save_json(server.CONFIG_FILE, cfg)
cfg = server.load_config()
sel = server.default_selection(cfg, {"appdata", "flash"})
assert sorted(sel["appdata"]) == ["altlast", "immich", "immich-db", "sonarr"] and "flash" not in sel, sel
os.makedirs(os.path.join(app, "neu-container"))
assert "neu-container" in server.default_selection(cfg, {"appdata"})["appdata"]
assert server.default_selection(cfg, {"libvirt"}) == {}                    # nicht gewählte Quelle: nichts
cfg2 = dict(cfg, exclude_dirs={}); assert server.default_selection(cfg2, {"appdata"}) == {}     # keine Abwahl -> alles

# Boot-Erkennung
usb = "/dev/sda1 /boot vfat rw 0 0\n"; zfs = "boot_pool/boot /boot zfs rw 0 0\n"
os.environ["UB_BOOT"] = "/boot"; engine.BOOT = "/boot"
assert engine.boot_info(usb)["kind"] == "usb" and engine.boot_info(zfs)["kind"] == "internal" and engine.boot_info("tmpfs / tmpfs rw 0 0\n")["kind"] == "unknown"
engine.BOOT = os.path.join(root, "boot2"); os.makedirs(engine.BOOT + "/config")
open(engine.BOOT + "/config/Pro.key", "w").write("k")
b = engine.boot_info(""); assert b["config"] and b["license_key"], b
print("SOURCES-TESTS OK")
