# Umbau auf restic (Entwurf und Stand)

Ziel: Backups wie bei Backup Butler – verschlüsselt, mit Versionen, dedupliziert, auf viele Ziele – und zusätzlich unser
Schwerpunkt "Server komplett neu aufsetzen" (Stick/Lizenz, Rescue-ISO, Steckbrief).

## Entscheidungen
- **restic für alles** (Daten und System). Die bisherigen `tar.zst`/age-Archive bleiben wiederherstellbar, neue Backups entstehen mit restic.
- **Oberfläche:** weiter ohne Build-Schritt (Vanilla-JS), im Aufbau wie bei Backup Butler, aber selbst geschrieben.
- **Reihenfolge:** 1) Engine + Ziele, 2) neue Oberfläche + Einrichtungsassistent + Notfallschlüssel, 3) OneDrive/Google Drive (rclone), 4) Restore-Programm für Mac/Windows.

## Modell
Ein **Lauf** besteht aus mehreren Snapshots mit gemeinsamem Tag `run:<Zeitstempel>`:
je Quelle `item:<id>`, je Datenbank-Dump `db:<name>` (per stdin), zuletzt ein Snapshot `meta` mit `manifest.json`,
Steckbrief und VM-XMLs. Erst mit `meta` gilt der Lauf als vollständig. Aufbewahrung (`keep_last/daily/weekly/monthly`)
und Löschen arbeiten auf ganzen Läufen; unvollständige Läufe werden nach einem Tag entfernt.

Verschlüsselung: restic (AES-256, Poly1305). **Backup-Passwort** liegt in `/config` (für geplante Läufe nötig),
**Notfallschlüssel** ist ein zweites restic-Passwort (`restic key add`), das nur einmal angezeigt wird.

## Stand
- [x] `app/resticeng.py`: Repo, Backup (Verzeichnis, Auswahl, Befehls-Ausgabe), Restore, ls, dump, check, Schlüssel, Läufe, Aufbewahrung; getestet mit restic 0.16 und 0.20.
- [x] Image enthält restic 0.20.0 (festgelegte Prüfsumme).
- [x] Ziele Ordner/USB/SMB/NFS: Zielverwaltung in den Einstellungen, Migration des alten Einzelziels, Backup-Passwort, Notfallschlüssel
- [x] Backup (mehrere Ziele), Wiederherstellen (ganz/einzelne Ordner), Datenbank-Dumps (Backup und Einspielen), Prüfen, Löschen, Aufbewahrung, Zeitplan/Benachrichtigung/Ping
- [x] S3 und SFTP (über rclone, mit festgelegter Server-Identität) als Ziele
- [x] Restore-Test für restic-Läufe (check mit Anteil der Daten, Stichproben-Restore, Dump-Prüfung)
- [x] Rescue-ISO mit restic und rclone (festgelegte Versionen); Passwort/Notfallschlüssel je Ziel eintragbar (`repo_password`)
- [ ] neue Oberfläche, Einrichtungsassistent, Notfallschlüssel
- [ ] OneDrive/Google Drive (rclone)
- [ ] Restore-Programm für Mac/Windows
