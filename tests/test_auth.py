"""Anmeldung: Passwort, Sitzung, Bremse und HTTP-Ablauf (mit echtem Server im Test):  python3 tests/test_auth.py"""
import http.client, json, os, sys, tempfile, threading, time
root = tempfile.mkdtemp(prefix="ubauth-")
os.environ.update(UB_CONFIG_DIR=os.path.join(root, "cfg"), UB_BOOT=os.path.join(root, "b"), UB_APPDATA=os.path.join(root, "a"), UB_DEST=os.path.join(root, "d"))
os.makedirs(os.path.join(root, "cfg"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import auth

# ---- Logik ----
cfg = os.path.join(root, "cfg")
a = auth.Auth(cfg, "")
assert not a.enabled and a.source is None
for bad in ("kurz", ""):
    if bad:
        try: a.set_password(bad); raise SystemExit("zu kurzes Passwort akzeptiert")
        except ValueError: pass
a.set_password("geheim-123")
assert a.enabled and a.source == "gui" and a.verify("geheim-123") and not a.verify("falsch") and not a.verify("")
assert oct(os.stat(os.path.join(cfg, "auth.json")).st_mode & 0o777) == "0o600" and "geheim" not in open(os.path.join(cfg, "auth.json")).read()
tok, life = a.make_token(False); assert life == 12 * 3600 and a.check_token(tok)
tok30, life30 = a.make_token(True); assert life30 == 30 * 86400
exp, sig = tok.split(".")
assert not a.check_token("") and not a.check_token("x") and not a.check_token(exp + ".00") and not a.check_token("1." + sig) and not a.check_token(str(int(exp) + 1000) + "." + sig)
old = a._sig; a._sig = lambda e: "x"; assert not a.check_token(tok); a._sig = old
# abgelaufen
assert not a.check_token("%d.%s" % (int(time.time()) - 5, a._sig(int(time.time()) - 5)))
# Passwort ändern: aktuelles nötig, alte Sitzungen ungültig
try: a.set_password("neues-passwort", "falsch"); raise SystemExit("Änderung ohne aktuelles Passwort")
except ValueError: pass
a.set_password("neues-passwort", "geheim-123")
assert a.verify("neues-passwort") and not a.verify("geheim-123") and not a.check_token(tok)
assert os.path.getsize(os.path.join(cfg, "session.key")) >= 64 and oct(os.stat(os.path.join(cfg, "session.key")).st_mode & 0o777) == "0o600"
assert auth.Auth(cfg, "").check_token(a.make_token()[0])             # überlebt einen Neustart
a.set_password("", "neues-passwort"); assert not a.enabled           # entfernen
# Umgebungsvariable hat Vorrang und ist nicht in der Oberfläche änderbar
e = auth.Auth(cfg, "env-pw")
assert e.source == "env" and e.verify("env-pw") and not e.verify("x")
try: e.set_password("etwas-anderes-123"); raise SystemExit("env-Passwort änderbar")
except ValueError: pass
import base64
assert e.check_basic("Basic " + base64.b64encode(b"x:env-pw").decode()) and not e.check_basic("Basic " + base64.b64encode(b"x:no").decode()) and not e.check_basic("Bearer x")
# Bremse
b = auth.Auth(cfg, "p"); assert b.wait_time("1.2.3.4") == 0
for _ in range(auth.MAX_FREE_FAILS - 1): b.failed("1.2.3.4")
assert b.wait_time("1.2.3.4") == 0
b.failed("1.2.3.4"); assert b.wait_time("1.2.3.4") > 0 and b.wait_time("9.9.9.9") == 0
b.succeeded("1.2.3.4"); assert b.wait_time("1.2.3.4") == 0
print("Logik OK")

# ---- HTTP: echter Server im Test ----
os.environ["UB_PASSWORD"] = "test-passwort"
import server
server.AUTH = auth.Auth(cfg, "test-passwort")
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(method, path, body=None, cookie=None, hdr=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"X-Requested-With": "ub", "Content-Type": "application/json"}; h.update(hdr or {})
    if cookie: h["Cookie"] = cookie
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse(); data = r.read(); return r.status, dict(r.getheaders()), data
st, hd, data = call("GET", "/")
assert st == 200 and b"login.js" in data and b"Anmelden" in data, (st, data[:200])
assert b"app.js" not in data
st, hd, data = call("GET", "/irgendwas/anderes"); assert st == 200 and b"login.js" in data
st, hd, _ = call("GET", "/api/status"); assert st == 401 and "WWW-Authenticate" not in hd         # kein Browser-Passwortdialog
assert call("GET", "/app.js")[0] == 200 and b"login.js" in call("GET", "/app.js")[2]               # Programm erst nach Anmeldung
assert call("GET", "/app.css")[0] == 200 and b"--accent" in call("GET", "/app.css")[2] and b"login.js" not in call("GET", "/logo.svg")[2] and call("GET", "/login.js")[0] == 200   # Logo: 200 (oder 404 ohne Logo-Dateien), nie die Anmeldeseite
assert call("POST", "/api/backup/start", {})[0] == 401 and call("DELETE", "/api/backup?name=x")[0] == 401
st, _, d = call("GET", "/api/session"); assert json.loads(d) == {"auth": True, "authed": False, "source": "env"}
assert call("POST", "/api/login", {"password": "x"}, hdr={"X-Requested-With": ""})[0] == 403          # CSRF-Header nötig
t0 = time.time(); st, hd, d = call("POST", "/api/login", {"password": "falsch"}); assert st == 401 and "Set-Cookie" not in hd and time.time() - t0 > 0.5
st, hd, d = call("POST", "/api/login", {"password": "test-passwort", "remember": True})
ck = hd["Set-Cookie"]; assert st == 200 and "HttpOnly" in ck and "SameSite=Strict" in ck and "Max-Age=%d" % (30 * 86400) in ck and "Secure" not in ck, ck
cookie = ck.split(";")[0]
st, _, d = call("GET", "/api/status", cookie=cookie); assert st == 200 and json.loads(d)["auth"] is True and json.loads(d)["auth_source"] == "env"
assert b"const S" in call("GET", "/app.js", cookie=cookie)[2] and b"Anmelden" not in call("GET", "/", cookie=cookie)[2]
assert call("GET", "/api/session", cookie=cookie)[2] and json.loads(call("GET", "/api/session", cookie=cookie)[2])["authed"] is True
assert call("GET", "/api/status", cookie="ub_session=" + cookie.split("=")[1][:-3] + "abc")[0] == 401        # gefälschtes Cookie
assert call("GET", "/api/status", hdr={"Authorization": "Basic " + base64.b64encode(b"u:test-passwort").decode()})[0] == 200   # Skripte
assert call("GET", "/api/status", hdr={"Authorization": "Basic " + base64.b64encode(b"u:test-passwort").decode(), "Sec-Fetch-Mode": "navigate"})[0] == 401   # Browser: gemerktes Basic zählt nicht
assert "Secure" in call("POST", "/api/login", {"password": "test-passwort"}, hdr={"X-Forwarded-Proto": "https"})[1]["Set-Cookie"]
# Passwort aus der Umgebung ist in der Oberfläche nicht änderbar
st, _, d = call("POST", "/api/auth/password", {"new": "ganz-neues-pw1"}, cookie=cookie); assert st == 400 and "UB_PASSWORD" in json.loads(d)["error"]
st, hd, _ = call("POST", "/api/logout", cookie=cookie); assert st == 200 and "Max-Age=0" in hd["Set-Cookie"]
# Bremse über HTTP: nach 5 Fehlversuchen 429
srv_auth = server.AUTH; srv_auth._fails.clear()
for _ in range(auth.MAX_FREE_FAILS): call("POST", "/api/login", {"password": "falsch"})
st, _, d = call("POST", "/api/login", {"password": "test-passwort"}); assert st == 429 and json.loads(d)["retry"] > 0
# in der Oberfläche verwaltetes Passwort: setzen, ändern, entfernen
server.AUTH = auth.Auth(os.path.join(root, "cfg2"), ""); os.makedirs(os.path.join(root, "cfg2"))
assert call("GET", "/api/status")[0] == 200                                           # ohne Passwort offen
st, hd, _ = call("POST", "/api/auth/password", {"new": "oberflaeche-pw"}); assert st == 200 and "ub_session=" in hd["Set-Cookie"]
ck2 = hd["Set-Cookie"].split(";")[0]
assert call("GET", "/api/status")[0] == 401 and call("GET", "/api/status", cookie=ck2)[0] == 200
st, _, d = call("POST", "/api/auth/password", {"new": "noch-ein-pw-123", "current": "falsch"}, cookie=ck2); assert st == 400
st, hd, _ = call("POST", "/api/auth/password", {"new": "noch-ein-pw-123", "current": "oberflaeche-pw"}, cookie=ck2)
assert st == 200 and call("GET", "/api/status", cookie=ck2)[0] == 401                  # alte Sitzung ungültig
ck3 = hd["Set-Cookie"].split(";")[0]; assert call("GET", "/api/status", cookie=ck3)[0] == 200
assert call("POST", "/api/auth/password", {"new": "", "current": "noch-ein-pw-123"}, cookie=ck3)[0] == 200 and call("GET", "/api/status")[0] == 200
srv.shutdown()
print("AUTH-TESTS OK")
