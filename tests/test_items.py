"""Quellen-Einstellungen: eingebaute Quellen bleiben benannt, leere Eingaben löschen nichts:  python3 tests/test_items.py"""
import os, sys, tempfile
root = tempfile.mkdtemp(prefix="ubitems-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_BOOT=os.path.join(root, "boot"), UB_DEST=os.path.join(root, "dest"))
os.makedirs(os.path.join(root, "cfg"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, server
d = {i["id"]: i for i in engine.default_items()}
cfgi = server.sanitize_config({"items": [
    {"id": "flash", "label": "", "path": "", "enabled": True, "sparse": True, "exclude": ["./bz*", "  "]},
    {"id": "appdata", "label": "Umbenannt", "path": "/mnt/cache/appdata/", "enabled": False, "builtin": False},
    {"id": "custom1", "label": "", "path": "/mnt/user/Fotos", "enabled": True},
    {"id": "custom2", "label": "Wurzel", "path": "/", "enabled": True},
    {"id": "custom3", "label": "Kaputt", "path": "relativ", "enabled": True},
    {"id": "custom4", "label": "System", "path": "/proc/1", "enabled": True}]})
by = {i["id"]: i for i in cfgi["items"]}
assert by["flash"]["label"] == d["flash"]["label"] and by["flash"]["path"] == d["flash"]["path"] and by["flash"]["sparse"] is False and by["flash"]["builtin"] is True
assert by["flash"]["exclude"] == ["./bz*"] and by["flash"]["enabled"] is True
assert by["appdata"]["label"] == d["appdata"]["label"] and by["appdata"]["path"] == "/mnt/cache/appdata" and by["appdata"]["builtin"] is True and by["appdata"]["enabled"] is False
assert by["custom1"]["label"] == "Eigener Ordner" and by["custom1"]["builtin"] is False
assert not {"custom2", "custom3", "custom4"} & set(by), sorted(by)
print("ITEMS-TESTS OK")
