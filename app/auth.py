"""Anmeldung an der Oberfläche: Passwort aus UB_PASSWORD oder in der Oberfläche gesetzt (scrypt-Hash),
Sitzungs-Cookie (signiert, serverseitig nicht gespeichert) und Bremse gegen Ausprobieren."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

SESSION_HOURS = 12
REMEMBER_DAYS = 30
MAX_FREE_FAILS = 5
MIN_LEN = 8


class Auth:
    def __init__(self, config_dir, env_password=""):
        self.dir = config_dir
        self.env_password = env_password or ""
        self._lock = threading.Lock()
        self._fails = {}                       # ip -> [Anzahl, gesperrt_bis]

    # -- Dateien ---------------------------------------------------------
    def _path(self, name):
        return os.path.join(self.dir, name)

    def _write(self, name, text):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._path(name) + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, self._path(name))

    def _secret(self):
        p = self._path("session.key")
        try:
            with open(p) as f:
                s = f.read().strip()
            if len(s) >= 32:
                return s.encode()
        except OSError:
            pass
        s = secrets.token_hex(32)
        self._write("session.key", s)
        return s.encode()

    def _stored(self):
        try:
            with open(self._path("auth.json")) as f:
                d = json.load(f)
            return d if d.get("hash") and d.get("salt") else None
        except (OSError, ValueError):
            return None

    # -- Zustand ---------------------------------------------------------
    @property
    def source(self):
        """'env' (Container-Variable), 'gui' (in der Oberfläche gesetzt) oder None (kein Passwort)."""
        if self.env_password:
            return "env"
        return "gui" if self._stored() else None

    @property
    def enabled(self):
        return self.source is not None

    def _version(self):
        """Ändert sich mit dem Passwort -> alte Sitzungen werden ungültig."""
        if self.env_password:
            return hashlib.sha256(b"env:" + self.env_password.encode()).hexdigest()[:16]
        st = self._stored()
        return st["hash"][:16] if st else "none"

    # -- Passwort ----------------------------------------------------------
    @staticmethod
    def _scrypt(pw, salt):
        return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)

    def verify(self, pw):
        pw = pw or ""
        if self.env_password:
            return hmac.compare_digest(pw.encode(), self.env_password.encode())
        st = self._stored()
        if not st:
            return False
        try:
            calc = self._scrypt(pw, bytes.fromhex(st["salt"])).hex()
        except ValueError:
            return False
        return hmac.compare_digest(calc, st["hash"])

    def set_password(self, new, current=None):
        """Setzt, ändert (current nötig) oder entfernt (new leer) das in der Oberfläche verwaltete Passwort."""
        if self.env_password:
            raise ValueError("Das Passwort kommt aus der Container-Variable UB_PASSWORD – dort ändern.")
        if self.enabled and not self.verify(current or ""):
            raise ValueError("Das aktuelle Passwort stimmt nicht.")
        if not new:
            try:
                os.unlink(self._path("auth.json"))
            except OSError:
                pass
            return
        if len(new) < MIN_LEN:
            raise ValueError("Das Passwort muss mindestens %d Zeichen lang sein." % MIN_LEN)
        salt = secrets.token_bytes(16)
        self._write("auth.json", json.dumps({"salt": salt.hex(), "hash": self._scrypt(new, salt).hex()}))

    # -- Sitzung -----------------------------------------------------------
    def _sig(self, exp):
        return hmac.new(self._secret(), ("%d.%s" % (exp, self._version())).encode(), hashlib.sha256).hexdigest()

    def make_token(self, remember=False):
        life = REMEMBER_DAYS * 86400 if remember else SESSION_HOURS * 3600
        exp = int(time.time()) + life
        return "%d.%s" % (exp, self._sig(exp)), life

    def check_token(self, token):
        if not self.enabled or not token or "." not in token:
            return False
        exp, _, sig = token.partition(".")
        try:
            exp_i = int(exp)
        except ValueError:
            return False
        return exp_i > time.time() and hmac.compare_digest(sig, self._sig(exp_i))

    def check_basic(self, header):
        """Für Skripte: Authorization: Basic …"""
        if not header or not header.startswith("Basic "):
            return False
        try:
            _, _, pw = base64.b64decode(header[6:]).decode().partition(":")
        except Exception:  # noqa
            return False
        return self.verify(pw)

    # -- Bremse ------------------------------------------------------------
    def wait_time(self, ip):
        with self._lock:
            f = self._fails.get(ip)
            return max(0, int(f[1] - time.time()) + 1) if f and f[1] > time.time() else 0

    def failed(self, ip):
        with self._lock:
            f = self._fails.setdefault(ip, [0, 0])
            f[0] += 1
            if f[0] >= MAX_FREE_FAILS:
                f[1] = time.time() + min(900, 15 * 2 ** (f[0] - MAX_FREE_FAILS))
            if len(self._fails) > 500:                 # Speicher begrenzen
                for k in [k for k, v in self._fails.items() if v[1] < time.time() and v[0] < MAX_FREE_FAILS][:250]:
                    self._fails.pop(k, None)

    def succeeded(self, ip):
        with self._lock:
            self._fails.pop(ip, None)
