"""Benachrichtigungskanäle gegen einen lokalen HTTP-Server:  python3 tests/test_notify.py"""
import json, os, sys, threading, http.server
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import notify
hits = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        hits.append((self.path, dict(self.headers), json.loads(self.rfile.read(n) or b"{}")))
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]
assert "gotify" in notify.TYPES and notify.FIELDS["gotify"] == ["url", "token"] and "token" in notify.SECRETS
notify.send({"type": "gotify", "url": base + "/", "token": "AbC123"}, "Titel", "Nachricht", "error")
path, hdr, body = hits[-1]
assert path == "/message" and hdr["X-Gotify-Key"] == "AbC123" and body == {"title": "Titel", "message": "Nachricht", "priority": 8}, (path, hdr, body)
notify.send({"type": "gotify", "url": base, "token": "t"}, "x", "y", "ok"); assert hits[-1][2]["priority"] == 3
notify.send({"type": "gotify", "url": base, "token": "t"}, "x", "y", "warn"); assert hits[-1][2]["priority"] == 5
assert "token" not in hits[-1][0]                       # Token nie in der URL
for bad in ({"type": "gotify", "url": "", "token": "t"}, {"type": "gotify", "url": base, "token": ""}, {"type": "gotify", "url": "ftp://x", "token": "t"}):
    try: notify.send(bad, "a", "b"); raise SystemExit("akzeptiert: %r" % bad)
    except ValueError: pass
res = notify.send_all([{"type": "gotify", "name": "G", "url": base, "token": "t"}, {"type": "gotify", "name": "Kaputt", "url": "http://127.0.0.1:1", "token": "t"}], "a", "b")
assert res[0] == ("G", None) and res[1][0] == "Kaputt" and res[1][1], res
srv.shutdown()
print("NOTIFY-TESTS OK")
