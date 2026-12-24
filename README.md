<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/logo/horizontal-dunkel.png"><img src="assets/logo/horizontal-hell.png" alt="Unraid Backup Manager" width="660"></picture></p>

# Unraid Backup Manager

Komplett-Backup und Wiederherstellung für Unraid mit moderner Web-GUI – auch als bootbares Rescue-System für Ventoy/USB.

- Verschlüsselte, versionierte und deduplizierte Backups ([restic](https://restic.net)) auf Ordner/USB, SMB, NFS, SFTP oder S3
- Zeitplan und Ziele je Quelle, Docker-Container und VM
- Datenbank-Dumps für PostgreSQL, MariaDB/MySQL und auf Wunsch SQLite
- Wiederherstellung in vier Schritten, bis zur einzelnen Datei
- Benachrichtigungen, Ping-Überwachung und automatischer Restore-Test

[Installation](#zwei-betriebsarten) · [Wiederherstellen](#wiederherstellen) · [Entwicklung](docs/ENTWICKLUNG.md)

## Was wird gesichert?

| Quelle | Inhalt | Standard |
|---|---|---|
| **Unraid-Stick** (`/boot`) | `config/` (Array-Zuordnung, Shares, Benutzer, Netzwerk, **Lizenzschlüssel**, **Plugins**, **Docker-Templates**), `extra/`, `syslinux/` | an |
| **Appdata** | Einstellungen/Datenbanken aller Container | an |
| **libvirt.img** | alle VM-Definitionen + NVRAM | an |
| **docker.img** | Docker-Image (meist unnötig, Templates genügen) | aus |
| **domains** | VM-Festplatten (groß!) | aus |
| Eigene Ordner | beliebig, in den Einstellungen | – |

Dazu ein **Inventar** (Container, VMs, Plugins) und die VM-XMLs als Klartext im `manifest.json`.
Die Backups sind restic-Repositories – man kommt auch ohne dieses Programm heran (siehe unten).

## Backup-Ziele und Verschlüsselung (restic)

Gesichert wird mit [restic](https://restic.net): **immer verschlüsselt** (AES-256), **mit Versionen** und **dedupliziert** –
nach dem ersten Vollbackup werden nur noch Änderungen übertragen. Unter *Einstellungen → Backup-Ziele* legst du ein oder
mehrere Ziele an:

- **Ordner / Laufwerk** (z. B. ein per Unassigned Devices eingebundenes USB-Laufwerk),
- **Netzwerk-Freigabe** per SMB oder NFS (Server, Freigabe, Unterordner, Zugangsdaten; „Verbindung testen“),
- **SFTP-Server** (z. B. Hetzner Storage Box) mit Passwort oder SSH-Schlüssel (ohne Passphrase). Vor dem ersten Speichern wird die
  **Server-Identität geprüft**: das Programm zeigt die Fingerabdrücke, du bestätigst sie, danach werden sie fest hinterlegt –
  ein untergeschobener Server wird abgelehnt. Technisch läuft SFTP über rclone.
- **S3-Speicher** (AWS, Wasabi, Backblaze B2, MinIO …): Server, Bucket, Ordner im Bucket, Zugriffs- und geheimer Schlüssel.

Jedes Backup kann auf alle oder ausgewählte Ziele gehen. In jedem Ziel liegt ein Repository im Ordner `unraid-backup-restic`.
Liegt dort schon eines (z. B. nach einer Neuinstallation), wird es weiterverwendet.

- Das **Backup-Passwort** wird automatisch erzeugt und liegt in `/config/restic.pass` (nicht im Ziel). Wer nur das Ziel stiehlt, kann nichts lesen.
- Der **Notfallschlüssel** (Einstellungen → Verschlüsselung) ist ein zweites Passwort für alle Repositories: ausdrucken oder im
  Passwortmanager sichern. Ohne Backup-Passwort *und* Notfallschlüssel sind die Backups unwiderruflich unlesbar.
- Im Docker-Container wird für SMB/NFS `--cap-add=SYS_ADMIN` benötigt (im Template/Compose enthalten).
- Das bisherige Einzelziel wird beim ersten Start automatisch zum Ziel „Standard“. **Alte Backups** (`tar.zst`/age) bleiben in
  der Liste (als „Altformat“) und lassen sich weiter wiederherstellen; neue entstehen nur noch mit restic.
- Aufbewahrung: die letzten *N* Läufe je Ziel; ein Lauf wird immer als Ganzes entfernt.
- Ohne dieses Programm: `restic -r <Ziel>/unraid-backup-restic snapshots` (Passwort oder Notfallschlüssel). Details in `RESTORE.txt` im Meta-Snapshot.

Geplant: OneDrive, Google Drive (siehe `docs/RESTIC.md`).

## Oberfläche

- **Übersicht:** Zustand, Speicherplatz und nächster Lauf; jede Quelle, jeder Container und jede VM mit Schalter,
  Zeitplan, Zielen und **letzter Sicherung**. Mit *Mehrere bearbeiten* änderst du viele Zeilen auf einmal.
  Die Plugins stehen darunter; sie werden mit der Unraid-Konfiguration gesichert.
- **Sichern:** gezielt auswählen, was jetzt gesichert wird, je Container bzw. VM.
- **Container und VMs beim Backup:** Gestoppt (und gedumpt) werden nur die, deren Ordner im Lauf enthalten sind.
  Danach werden sie wieder gestartet, auch nach Abbruch oder Fehler.
- **Symbole** der Container und Plugins, hell/dunkel, einklappbare Seitenleiste.

## Wiederherstellen

Der Assistent führt durch vier Schritte: **Was** → **welche Version** → **welche Dateien** → **wohin**.

- Bei Appdata und VMs steht an jeder Version, welche Container bzw. VMs darin gesichert sind.
- Alles zurückholen oder im Backup blättern und einzelne Dateien und Ordner anhaken.
- Ziel ist der ursprüngliche Ort oder ein anderer Ordner. Vorhandenes wird wahlweise umbenannt (`.pre-restore-…`,
  empfohlen), überschrieben, nur bei Änderungen ersetzt oder nicht angefasst.
- Datenbank-Dumps werden einzeln in den laufenden Container eingespielt.

## Weitere Funktionen

- **Benachrichtigungen:** ntfy, Gotify, Telegram, Discord, Webhook oder E-Mail (SMTP) – bei Erfolg und/oder Fehler,
  mit Testknopf. Einstellbar unter *Einstellungen → Benachrichtigungen*.
  Die Erfolgsmeldung nennt die gesicherten Container, VMs, Ordner und Ziele.
- **Server-Steckbrief:** Mit jedem Backup entsteht `steckbrief.html` (druckbar): Netzwerk, Shares, Container mit
  Ports/Pfaden, VMs, Plugins, Lizenzdatei und – wenn `/var/local/emhttp` eingebunden ist – die Platten-Zuordnung
  mit Seriennummern.

## Restore-Test

Bei **restic-Backups** prüft der Test: (1) die Repository-Struktur und einen einstellbaren Anteil (Standard 5 %) der gespeicherten
Daten komplett (`restic check --read-data-subset`), (2) je Quelle zufällige Dateien, die in ein RAM-Verzeichnis zurückgeholt und
auf Größe geprüft werden, (3) Datenbank-Dumps (lesbar, plausibel; SQLite mit `integrity_check`). Bei Cloud-Zielen verursacht
der gelesene Anteil Datenverkehr – klein halten. Für **Altformat-Archive** gilt das Folgende.

Eine Prüfsumme zeigt nur, dass eine Datei unverändert ist – nicht, dass sich das Backup wiederherstellen lässt. Der
**Restore-Test** (Einstellungen → *Restore-Test*, per Zeitplan oder „Jetzt testen“) prüft das neueste (oder ein zufälliges)
Backup wirklich:

1. SHA-256 jeder Datei,
2. jedes Archiv wird komplett entschlüsselt/entpackt und gelesen (bei sehr großen Archiven nur die ersten 20.000 Einträge),
3. zufällige Dateien werden probeweise entpackt und auf Existenz und Größe geprüft (ein RAM-Verzeichnis, danach gelöscht),
4. Datenbank-Dumps werden gelesen und plausibilisiert, SQLite-Dateien mit `PRAGMA integrity_check`.

Bei Fehlern kommt eine Benachrichtigung; das Ergebnis steht auf der Übersicht. **Verschlüsselte Backups** lassen sich
zeitgesteuert nur per Prüfsumme testen, weil der Server den privaten Schlüssel nicht kennt. Beim manuellen Test kann der
Schlüssel für den vollständigen Test angegeben werden (wird nur kurz im RAM gehalten).

## Lücken im Backup

Die Übersicht warnt, wenn etwas **nicht automatisch gesichert** wird: ausgeschaltete Container, VMs und Ordner, Quellen ohne aktiven
Zeitplan und Quellen, die der letzte geplante Lauf nicht gesichert hat (gemeldet 4 Stunden nach der geplanten Zeit).
Was Absicht ist, hakst du mit „So ist es gewollt“ ab. Schaltest du etwas selbst in der Liste aus oder auf „Nur manuell“, gilt das als Absicht.

Auf Wunsch kommt dazu eine Benachrichtigung (*Einstellungen → Benachrichtigungen → Bei Lücken*): höchstens einmal am Tag ab 9 Uhr,
sofort bei neuen Lücken, sonst einmal pro Woche als Erinnerung.

## Ping-Überwachung

Benachrichtigungen melden nur, was passiert ist – wenn der Server aus ist oder der Zeitplan nicht läuft, kommt *nichts*.
Die Ping-Überwachung dreht das um: Nach jedem Backup ruft das Programm eine URL bei einem Überwachungsdienst auf, der
Alarm schlägt, wenn der Ping zur erwarteten Zeit **ausbleibt**. Einstellungen → *Ping-Überwachung*:

- **Healthchecks.io** (oder selbst gehostet): Ping-URL der Prüfung. Gesendet werden `/start` (Backup beginnt), Erfolg und
  `/fail` mit der Fehlermeldung. Als Zeitplan der Prüfung dein Backup-Intervall plus Karenzzeit einstellen.
- **Uptime Kuma**: Push-URL eines Monitors vom Typ „Push“; gesendet wird `status=up` bzw. `down` mit Meldung.
- **Einfache URL**: wird nach jedem erfolgreichen Backup aufgerufen.

Gepingt werden nur Backups (nicht Restore/Prüfung). Die URL enthält meist ein Geheimnis und wird daher nie an die
Oberfläche zurückgegeben (nur der Hostname). Jeder Ping wird bis zu dreimal versucht; schlägt er fehl, erscheint eine
Warnung im Backup-Log, das Backup selbst bleibt gültig.

## Zeitpläne und Ziele je Quelle

Auf der **Übersicht** hat jede Quelle (Unraid-Boot, VM-Definitionen, eigene Ordner), jeder **Docker-Container** und jede **VM** einen Schalter,
einen **Zeitplan** und **Ziele**. Container und VMs erben beides von „Appdata“ bzw. den VM-Festplatten, solange sie nichts Eigenes haben.
Zeitpläne legst du unter *Einstellungen → Zeitpläne* an („Standard“ plus beliebig viele eigene, z. B. stündlich für Home Assistant,
wöchentlich für eine Windows-VM); „Nur manuell“ nimmt eine Quelle aus dem Zeitplan, „Jetzt sichern“ sichert trotzdem alles.

- Zu einem Zeitpunkt fällige Zeitpläne laufen nacheinander; je Zeitplan und Ziel-Kombination entsteht ein eigener Lauf.
- Die **Aufbewahrung** („letzte N Läufe“) gilt **je Zeitplan**: häufige Läufe verdrängen seltene nicht.
- Ein abgeschalteter Container gibt seine Ordner nur frei, wenn kein anderer aktiver Container sie mitbenutzt.

## Datenbank-Dumps

Eine Dateikopie einer laufenden Datenbank ist oft unbrauchbar. Deshalb werden **PostgreSQL-** und **MariaDB/MySQL-Container**
(erkannt am Image-Namen, auch `linuxserver/mariadb`, `postgis`, `pgvecto-rs` …) vor dem Backup per Dump gesichert
(`pg_dumpall` bzw. `mariadb-dump --single-transaction`, im Container ausgeführt; Zugangsdaten aus dessen Umgebungsvariablen
`POSTGRES_USER`, `MARIADB_ROOT_PASSWORD`/`MYSQL_ROOT_PASSWORD`). Die Dumps liegen wie alles andere verschlüsselt im
restic-Repository und sind im Manifest aufgeführt. Meldet ein MariaDB-Dump „Access denied“, passt das Passwort in der
Container-Variable nicht zum tatsächlichen Root-Passwort.

- Ein fehlgeschlagener Dump bricht das Backup nicht ab, wird aber als Warnung protokolliert und im Manifest vermerkt.
- Optional (Einstellungen): **SQLite-Dateien** in Appdata (`.db`/`.sqlite`) werden per `sqlite3 .backup` gesichert.
- *Wiederherstellen* → *Datenbank-Dumps* → Version wählen → *Einspielen*. SQL-Dumps gehen in den laufenden Container
  (am besten eine frische, leere Datenbank), SQLite-Dateien ersetzen das Original (das als `.pre-restore-…` bleibt).
- Nicht abgedeckt: MongoDB, Redis (Container ggf. stoppen lassen).

## Alte Archive (Altformat)

Frühere Versionen haben `tar.zst`-Archive geschrieben, optional mit [age](https://age-encryption.org) verschlüsselt.
Sie lassen sich weiter wiederherstellen; verschlüsselte fragen dabei nach dem privaten Schlüssel. Ohne dieses Programm:
`age -d -i schluessel.txt appdata.tar.zst.age | tar --zstd -xpf - -C /ziel`

## USB-Stick oder interne Boot-Platte

Unraid läuft entweder vom **USB-Stick** oder (ab 7.3) von einer **internen Boot-Platte** (NVMe/SSD, ZFS). Beides wird gesichert:
Die Quelle „Unraid-Boot“ ist `/boot` (mit `config/`: Lizenz, Plugins, Docker-Vorlagen, Einstellungen); das Programm erkennt die Art
selbst und zeigt sie bei der Quelle an. Beim **Wiederherstellen** gilt: Eine interne Boot-Platte lässt sich aus dem Rescue-System nicht
direkt beschreiben. Die Konfiguration kommt auf einen **temporären Stick** (mit dem Unraid USB Creator erstellt); davon booten und in
Unraid unter *Einstellungen → Onboarding-Assistent* wieder auf die interne Boot-Platte umstellen (laut
[Unraid-Dokumentation](https://docs.unraid.net/unraid-os/getting-started/set-up-unraid/internal-boot-faq/)). Die Lizenz bleibt erhalten.

## Zwei Betriebsarten

### 1. Docker-Container auf dem laufenden Unraid (tägliche Backups, Zeitplan)

Das Image liegt in der GitHub-Registry: `ghcr.io/alexanderschubert/unraid-backup-manager` (`:latest` = freigegebener Stand, `:dev` = Testversion).
Vorlage für Unraid: `docker/unraid-template.xml` (nach `/boot/config/plugins/dockerMan/templates-user/` kopieren, dann *Docker → Add Container*).
Solange das Paket privat ist, ist vorher `docker login ghcr.io` nötig. Schritt für Schritt (auch für die Testversion): [docs/INSTALL-DEV.md](docs/INSTALL-DEV.md).

GUI: `http://<unraid-ip>:8787`. Beim ersten Start führt ein Assistent durch Notfallschlüssel, Backup-Ziel und Auswahl.

Alternativ: `docker compose -f docker/docker-compose.yml up -d --build`.

Anmeldung: Mit der Container-Variable `UB_PASSWORD` – oder in der Oberfläche unter *Einstellungen → Zugang zur Oberfläche* –
lässt sich ein Passwort setzen; dann erscheint eine **Anmeldeseite** (Sitzung 12 Stunden, „Angemeldet bleiben“ 30 Tage, Bremse nach
5 Fehlversuchen; das in der Oberfläche gesetzte Passwort liegt nur als scrypt-Hash in `/config/auth.json`). Skripte können weiter
`Authorization: Basic` verwenden. Passwort vergessen: `/config/auth.json` löschen oder `UB_PASSWORD` setzen.
Ohne HTTPS nicht ins Internet stellen (Reverse-Proxy mit `X-Forwarded-Proto: https` setzt das Cookie als „Secure“). Der Container hat Root-Zugriff auf
Stick und Shares – nicht ins Internet stellen.

### 2. Rescue-System (Neuinstallation, bootbar über Ventoy/USB)

**Variante A – eigenes ISO (empfohlen):** Auf einem Rechner mit Docker:

```bash
sh rescue/build-iso.sh        # erzeugt rescue/out/*.iso (Alpine Linux + diese App)
```

Uhrzeiten zeigt das Rescue-System in der Zeitzone Europe/Berlin. Für eine andere beim Bauen `UB_TZ` setzen,
z. B. `UB_TZ=Europe/Vienna sh rescue/build-iso.sh`.

ISO einfach auf den Ventoy-Stick kopieren, davon booten (BIOS und UEFI, Secure Boot im BIOS ausschalten). Nach ca. einer Minute
startet die GUI **automatisch im Vollbild auf dem Bildschirm des Servers** (Kiosk-Modus, deutsches
Tastaturlayout). Zusätzlich ist sie im Netz unter `http://<ip>:8787` erreichbar. Benötigt ca. 4 GB RAM. Dasselbe ISO lässt sich mit `dd`/Balena Etcher auch
direkt auf einen eigenen Stick schreiben.

**Beenden:** Links unten gibt es **Neu starten** und **Ausschalten**, auch vom Browser im Netz aus. Eingebundene Laufwerke werden vorher
gelöst und alle Daten fertig geschrieben. Ein kurzer Druck auf die Einschalttaste am Gehäuse fährt ebenfalls sauber herunter.

**Variante B – ohne ISO-Bau:** Den Ordner `app/` auf die Daten-Partition des Ventoy-Sticks legen,
ein beliebiges Linux-Live-ISO mit Python 3 (z. B. *SystemRescue*) daneben legen, davon booten und:

```bash
sh /pfad/zum/ventoy-stick/app/run-rescue.sh
```

## Wiederherstellung nach Neuinstallation

1. Frischen Unraid-Stick mit dem offiziellen USB Creator erstellen.
2. Vom Rescue-Stick booten, im Browser öffnen.
3. **Einstellungen → Backup-Ziele**: dein Ziel anlegen (Freigabe, SFTP, S3 oder eingebundene Platte), „Verbindung testen“. Liegt dort ein Repository mit anderem Passwort (das ist nach einer Neuinstallation immer so), trägst du das **Backup-Passwort oder den Notfallschlüssel** ein. Das Rescue-System enthält restic und rclone.
4. **Laufwerke**: den neuen Unraid-Stick (Label `UNRAID`) einbinden.
5. **Wiederherstellen**: „Unraid-Boot“ → Version → *Nur Konfiguration* → anderer Ordner = eingebundener Stick (`/mnt/ub/<name>`). (Ältere Archive findest du dort unter „Backups im alten Format“.)
6. Mit dem neuen Stick Unraid starten, Array starten.
7. Appdata/VMs zurückspielen (Container-Modus von hier aus) und Container über
   *Apps → Previous Apps* neu installieren.

Wichtig:
- **Lizenz** ist an die GUID des Sticks gebunden → bei neuem Stick Lizenzübertragung im Unraid-Konto.
- **Nie direkt auf Array-Disks schreiben** (Parität!). Im Rescue-System nur auf Stick, Cache-Pools
  und Backup-Laufwerke. Array-Daten erst nach Array-Start aus Unraid heraus zurückspielen.
- Beim Wiederherstellen des Sticks wird eine vorhandene `config` vorher nach `config.pre-restore-*` kopiert.

## Entwicklung / Test

```bash
python3 tests/test_engine.py                       # Ende-zu-Ende-Test mit Fake-Unraid-Baum
UB_BOOT=… UB_APPDATA=… UB_DEST=… python3 app/server.py   # GUI lokal ausprobieren
```

Nur Python-Standardbibliothek, Frontend ohne externe Abhängigkeiten (läuft offline im Rescue-System).

## Bekannte Grenzen

- `docker.img` und VM-Disks sind nur konsistent, wenn Docker/VMs ruhen (Option „VMs herunterfahren“).
- Zeitplan läuft nur, solange der Container läuft.
- Zeitpläne laufen nach der Zeitzone des Containers (Variable `TZ`). Unraid setzt sie bei Docker-Vorlagen selbst; bei Compose steht sie in der Datei.
