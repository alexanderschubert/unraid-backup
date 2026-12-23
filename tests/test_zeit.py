"""Zeitangaben tragen die Zeitzone des Servers."""
import os
import sys
import time

os.environ["TZ"] = "Europe/Berlin"
time.tzset()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import engine  # noqa: E402

for given, want in [
        ("2026-12-23T14:28:03.619193123Z", "2026-12-23T15:28:03+01:00"),       # restic, in UTC gesichert
        ("2026-07-01T03:00:00.5+02:00", "2026-07-01T03:00:00+02:00"),          # restic, in Ortszeit gesichert
        ("2026-07-01T03:00:00", "2026-07-01T03:00:00+02:00"),                  # alte Angabe ohne Zeitzone
        ("", ""), ("kaputt", "kaputt")]:
    got = engine.iso_local(given)
    assert got == want, (given, got, want)
assert engine.iso_local()[-6:] in ("+01:00", "+02:00")
print("OK: Zeitangaben")
