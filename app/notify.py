"""Benachrichtigungen (ntfy, Telegram, Discord, Webhook, E-Mail). Nur Standardbibliothek."""
import json
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage

TYPES = {
    "ntfy": "ntfy",
    "telegram": "Telegram",
    "discord": "Discord",
    "webhook": "Webhook (JSON)",
    "smtp": "E-Mail (SMTP)",
}
# Felder je Typ; Geheimnisse werden nie an die GUI zurückgegeben
FIELDS = {
    "ntfy": ["url", "topic", "token"],
    "telegram": ["token", "chat_id"],
    "discord": ["url"],
    "webhook": ["url"],
    "smtp": ["host", "port", "security", "user", "password", "sender", "to"],
}
SECRETS = ("token", "password")
TIMEOUT = 15


def _post_json(url, payload, headers=None):
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL muss mit http:// oder https:// beginnen")
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "unraid-backup", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        r.read(1024)


def send(target, title, message, level="info"):
    """Sendet an ein Ziel. Wirft eine Exception bei Fehlern."""
    t = target.get("type")
    if t == "ntfy":
        base = target.get("url", "").strip().rstrip("/") or "https://ntfy.sh"
        topic = target.get("topic", "").strip()
        if not topic:
            raise ValueError("ntfy: Topic fehlt")
        hdr = {"Authorization": "Bearer " + target["token"]} if target.get("token") else {}
        prio = {"error": 4, "warn": 3}.get(level, 3)
        tags = {"error": ["x"], "warn": ["warning"], "ok": ["white_check_mark"]}.get(level, [])
        _post_json(base, {"topic": topic, "title": title, "message": message, "priority": prio, "tags": tags}, hdr)
    elif t == "telegram":
        if not target.get("token") or not target.get("chat_id"):
            raise ValueError("Telegram: Bot-Token und Chat-ID nötig")
        _post_json("https://api.telegram.org/bot%s/sendMessage" % target["token"],
                   {"chat_id": target["chat_id"], "text": "%s\n%s" % (title, message)})
    elif t == "discord":
        _post_json(target.get("url", ""), {"content": "**%s**\n%s" % (title, message)})
    elif t == "webhook":
        _post_json(target.get("url", ""), {"title": title, "message": message, "level": level})
    elif t == "smtp":
        host = target.get("host", "").strip()
        to = target.get("to", "").strip()
        if not host or not to:
            raise ValueError("E-Mail: Server und Empfänger nötig")
        security = target.get("security", "starttls")
        port = int(target.get("port") or (465 if security == "ssl" else 587 if security == "starttls" else 25))
        msg = EmailMessage()
        msg["Subject"] = title
        msg["From"] = target.get("sender") or target.get("user") or "unraid-backup@localhost"
        msg["To"] = to
        msg.set_content(message)
        ctx = ssl.create_default_context()
        if security == "ssl":
            srv = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=ctx)
        else:
            srv = smtplib.SMTP(host, port, timeout=TIMEOUT)
        with srv:
            if security == "starttls":
                srv.starttls(context=ctx)
            if target.get("user"):
                srv.login(target["user"], target.get("password", ""))
            srv.send_message(msg)
    else:
        raise ValueError("Unbekannter Typ: %r" % t)


def send_all(targets, title, message, level="info"):
    """-> Liste von (name, fehler|None)"""
    out = []
    for t in targets:
        try:
            send(t, title, message, level)
            out.append((t.get("name") or t.get("type"), None))
        except Exception as e:  # noqa
            out.append((t.get("name") or t.get("type"), str(e)))
    return out
