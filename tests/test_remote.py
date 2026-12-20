"""Tests für S3- und SFTP-Ziele (braucht restic, rclone; für SFTP zusätzlich sshd und root):  python3 tests/test_remote.py
S3 wird mit `rclone serve s3` nachgestellt, SFTP mit einem lokalen sshd."""
import os, shutil, signal, socket, subprocess, sys, tempfile, time
root = tempfile.mkdtemp(prefix="ubremote-")
boot, appdata, cfgdir = [os.path.join(root, d) for d in ("boot", "appdata", "cfg")]
os.environ.update(UB_BOOT=boot, UB_APPDATA=appdata, UB_SYSTEM=os.path.join(root, "system"), UB_DOMAINS=os.path.join(root, "dom"),
                  UB_DEST=os.path.join(root, "dest"), UB_CONFIG_DIR=cfgdir, UB_MOUNT_ROOT=os.path.join(root, "mnt"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import engine, resticeng as R
if not (R.binary() and shutil.which("rclone")):
    print("(restic/rclone nicht installiert – Tests übersprungen)"); sys.exit(0)
import runs, targets as T
runs.configure(cfgdir)

def w(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(d)
w(boot + "/config/Pro.key", "KEY"); w(boot + "/config/ident.cfg", 'NAME="Tower"\n'); w(boot + "/changes.txt", "# Version 7.0.1 2025-01-01\n")
w(appdata + "/plex/db.txt", "PLEX" * 500)
mgr = engine.JobManager()
def run(fn):
    j = mgr.start("t", "t", fn)
    while j.state == "running": time.sleep(0.05)
    return j
cfg = engine.default_config(); cfg["stop_containers"] = False; cfg["db_dumps"] = {"enabled": False, "sqlite": False, "skip": []}
cfg["items"] = [i for i in cfg["items"] if i["id"] in ("flash", "appdata")]
procs = []
def port_open(p):
    try: socket.create_connection(("127.0.0.1", p), timeout=0.5).close(); return True
    except OSError: return False
def wait_port(p):
    for _ in range(60):
        if port_open(p): return
        time.sleep(0.25)
    raise SystemExit("Port %d kam nicht hoch" % p)

# ---- Eingabeprüfung (ohne Netzwerk) ----
good_s3 = {"id": "s3", "name": "S3", "kind": "s3", "endpoint": "s3.example.com", "bucket": "mein-bucket", "prefix": "unraid-backup",
           "access_key": "AKIA123", "secret_key": "geheim123", "https": True}
t_ = T.sanitize(good_s3); assert t_["secret_key"] == "geheim123" and t_["https"] is True
assert T.sanitize(dict(good_s3, secret_key=""), t_)["secret_key"] == "geheim123"          # leer = gespeichert behalten
pub = T.public(t_); assert "secret_key" not in pub and pub["has_secret_key"]
for bad in (dict(good_s3, bucket="a b"), dict(good_s3, bucket="x"), dict(good_s3, endpoint="ex ample.com"), dict(good_s3, endpoint="a/b"),
            dict(good_s3, access_key=""), dict(good_s3, secret_key=""), dict(good_s3, prefix="../x"), dict(good_s3, region="eu west")):
    try: T.sanitize(bad); raise SystemExit("akzeptiert: %r" % bad)
    except ValueError: pass
HK = "[127.0.0.1]:2222 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
good_sf = {"id": "sf", "name": "SFTP", "kind": "sftp", "host": "nas.local", "port": 22, "user": "alex", "auth": "password", "password": "pw", "path": "backups", "host_key": HK}
T.sanitize(good_sf)
for bad in (dict(good_sf, host_key=""), dict(good_sf, host_key="kein schluessel"), dict(good_sf, password=""), dict(good_sf, user="a b"), dict(good_sf, port=0),
            dict(good_sf, host="x y"), dict(good_sf, path="../etc"), dict(good_sf, auth="key", key="egal"),
            dict(good_sf, auth="key", key="-----BEGIN ENCRYPTED PRIVATE KEY-----\nxx\n-----END ENCRYPTED PRIVATE KEY-----")):
    try: T.sanitize(bad); raise SystemExit("akzeptiert: %r" % bad)
    except ValueError: pass
print("Eingabeprüfung OK")

try:
    # ---- S3 ----
    bucket_root = os.path.join(root, "s3data"); os.makedirs(bucket_root + "/ub-test")
    s3 = subprocess.Popen(["rclone", "serve", "s3", "--addr", "127.0.0.1:9100", "--auth-key", "AK12345,SK1234567890abc", bucket_root],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); procs.append(s3)
    wait_port(9100)
    t_s3 = T.sanitize({"id": "s3", "name": "S3 lokal", "kind": "s3", "endpoint": "127.0.0.1:9100", "bucket": "ub-test", "prefix": "unraid-backup",
                       "access_key": "AK12345", "secret_key": "SK1234567890abc", "https": False})
    cfg["targets"] = [t_s3]
    j = run(lambda j: runs.run_backup(j, cfg, ["flash", "appdata"])); assert j.state == "done", j.error
    runs.invalidate()
    lst = runs.list_runs(cfg); assert len(lst) == 1 and lst[0]["target"] == "s3", lst
    # nichts im Klartext im Bucket
    blob = b"".join(open(os.path.join(dp, f), "rb").read() for dp, _, fs in os.walk(bucket_root) for f in fs)
    assert b"PLEXPLEXPLEX" not in blob and b"Pro.key" not in blob, "Klartext im S3-Speicher"
    out = os.path.join(root, "r-s3")
    j = run(lambda j: runs.run_restore(j, cfg, lst[0]["name"], [{"id": "appdata", "target": out, "only": []}])); assert j.state == "done", j.error
    assert open(out + "/plex/db.txt").read() == "PLEX" * 500
    cfg["restore_test"] = {"sample": 3, "read_percent": 100, "which": "latest"}
    j = run(lambda j: runs.run_restore_test(j, cfg, lst[0]["name"])); assert j.state == "done", j.error
    # falscher Schlüssel -> verständlicher Fehler
    bad_s3 = dict(t_s3, secret_key="falsch12345")
    j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[bad_s3]), ["flash"])); assert j.state == "error" and "S3" in j.error or j.state == "error", j.error
    print("S3 OK")

    # ---- SFTP ----
    if shutil.which("sshd") and os.geteuid() == 0:
        subprocess.run(["ssh-keygen", "-A"], check=True, capture_output=True)
        subprocess.run(["adduser", "-D", "-s", "/bin/sh", "tester"], capture_output=True)
        subprocess.run(["chpasswd"], input="tester:pw12345678\n", text=True, check=True)
        os.makedirs("/run/sshd", exist_ok=True)
        ssh = subprocess.Popen(["/usr/sbin/sshd", "-D", "-p", "2222", "-o", "PasswordAuthentication=yes", "-o", "PubkeyAuthentication=yes",
                                "-o", "Subsystem=sftp internal-sftp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); procs.append(ssh)
        wait_port(2222)
        keys = T.scan_host_key("127.0.0.1", 2222)
        assert keys and keys[0]["fingerprint"].startswith("SHA256:") and keys[0]["type"] == "ssh-ed25519", keys
        hk = "\n".join(k["line"] for k in keys)
        base = {"id": "sf", "name": "SFTP", "kind": "sftp", "host": "127.0.0.1", "port": 2222, "user": "tester", "path": "backups", "host_key": hk}
        t_pw = T.sanitize(dict(base, auth="password", password="pw12345678"))
        cfg["targets"] = [t_pw]
        j = run(lambda j: runs.run_backup(j, cfg, ["flash", "appdata"])); assert j.state == "done", j.error
        runs.invalidate()
        lst = runs.list_runs(cfg); assert len(lst) == 1, lst
        assert os.path.isdir("/home/tester/backups/unraid-backup-restic"), os.listdir("/home/tester")
        out = os.path.join(root, "r-sftp")
        j = run(lambda j: runs.run_restore(j, cfg, lst[0]["name"], [{"id": "flash", "target": out, "only": ["./config"]}])); assert j.state == "done", j.error
        assert open(out + "/config/Pro.key").read() == "KEY"
        # falsches Passwort
        j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[dict(t_pw, password="falsch")]), ["flash"])); assert j.state == "error", "falsches Passwort akzeptiert"
        # falscher Host-Schlüssel (Man-in-the-middle) wird abgelehnt
        evil = "[127.0.0.1]:2222 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEvilEvilEvilEvilEvilEvilEvilEvilEvilEvilEvilEvil"
        j = run(lambda j: runs.run_backup(j, dict(cfg, targets=[dict(t_pw, host_key=evil)]), ["flash"])); assert j.state == "error", "falscher Host-Schlüssel akzeptiert"
        # Schlüssel-Anmeldung
        kdir = os.path.join(root, "k"); os.makedirs(kdir)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", kdir + "/id", "-q"], check=True)
        os.makedirs("/home/tester/.ssh", exist_ok=True)
        shutil.copy(kdir + "/id.pub", "/home/tester/.ssh/authorized_keys")
        subprocess.run(["chown", "-R", "tester:tester", "/home/tester/.ssh"], check=True); os.chmod("/home/tester/.ssh", 0o700); os.chmod("/home/tester/.ssh/authorized_keys", 0o600)
        t_key = T.sanitize(dict(base, id="sk", name="SFTP Schlüssel", auth="key", key=open(kdir + "/id").read(), path="backups-key"))
        cfg["targets"] = [t_key]
        j = run(lambda j: runs.run_backup(j, cfg, ["flash"])); assert j.state == "done", j.error
        assert oct(os.stat(os.path.join(cfgdir, "keys", "sk")).st_mode & 0o777) == "0o600"
        print("SFTP OK")
    else:
        print("(sshd/root nicht vorhanden – SFTP-Test übersprungen)")
finally:
    for p in procs:
        try: p.send_signal(signal.SIGTERM); p.wait(timeout=5)
        except Exception: p.kill()
    shutil.rmtree(root, ignore_errors=True)
print("REMOTE-TESTS OK")
