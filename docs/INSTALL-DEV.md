# Testversion (`:dev`) auf Unraid installieren

Die Testversion läuft **neben** der normalen Version: eigener Port (8788), eigener Einstellungsordner
(`/mnt/user/appdata/unraid-backup-dev`). Sie sichert nur, wenn du es startest – sonst passiert nichts.

## 1. Zugriff auf das Image

Das Image liegt in der GitHub-Registry `ghcr.io/alexanderschubert/unraid-backup-manager:dev`. Solange das Paket privat ist, brauchst du einen Login:

1. Auf GitHub: *Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token (classic)*.
   Nur **`read:packages`** anhaken (kein `repo`). Fine-grained Tokens funktionieren für `ghcr.io` nicht.
2. Auf dem Unraid-Server im Terminal:
   ```bash
   docker login ghcr.io -u alexanderschubert
   ```
   Passwort = der Token (wird beim Tippen nicht angezeigt). Der Login geht beim Neustart von Unraid verloren (nur nötig für Updates).

*Alternative ohne Token:* GitHub → Profil → *Packages* → `unraid-backup-manager` → *Package settings* → *Change visibility* → *Public*.
Das Image enthält nur den Programmcode, keine Zugangsdaten.

## 2. Container anlegen

**Variante A – Vorlage:** Die Datei `docker/unraid-template-dev.xml` aus dem Repository nach
`/boot/config/plugins/dockerMan/templates-user/my-unraid-backup-manager-dev.xml` kopieren. Dann *Docker → Add Container → Template:
unraid-backup-manager-dev* wählen und *Apply*.

**Variante B – von Hand:** *Docker → Add Container*, Felder:

| Feld | Wert |
|---|---|
| Name | `unraid-backup-manager-dev` |
| Repository | `ghcr.io/alexanderschubert/unraid-backup-manager:dev` |
| Network Type | Bridge |
| Extra Parameters | `--cap-add=SYS_ADMIN` (nötig für SMB/NFS-Ziele) |
| Port | Host 8788 → Container 8787 |
| Pfad `/boot` | `/boot` (zum Testen **Read only**) |
| Pfad `/mnt/user` | `/mnt/user` |
| Pfad `/config` | `/mnt/user/appdata/unraid-backup-dev` |
| Pfad `/var/run/docker.sock` | `/var/run/docker.sock` |
| Pfad `/var/run/libvirt` | `/var/run/libvirt` |
| Pfad `/var/local/emhttp` | `/var/local/emhttp` (Read only, optional) |
| Variable `UB_PASSWORD` | optional: Passwort für die Oberfläche |

Öffnen: `http://<Unraid-IP>:8788`.

**Symbol im Docker-Tab:** Die Vorlagen verweisen auf das Logo im Repository. Bei einem schon angelegten Container unter
*Docker → Container → Edit → Advanced View → Icon URL* eintragen:
`https://raw.githubusercontent.com/alexanderschubert/unraid-backup-manager/main/assets/logo/icon-256.png`
Unraid lädt das Bild ohne Anmeldung; es erscheint erst, wenn das Repository öffentlich ist.

## 3. Was du testen solltest

1. Einrichtungsassistent: Notfallschlüssel erzeugen und sichern, Ziel anlegen (am besten ein **anderes Gerät**), Auswahl.
2. Ein kleines Backup (nur Stick) starten, danach unter *Wiederherstellen* eine Datei in einen **anderen Ordner** zurückholen.
3. *Einstellungen → Restore-Test → Jetzt testen*.
4. Mit Datenbank-Containern: *Protokoll* prüfen, ob die Dumps erstellt wurden.

Die normale Version und deine Daten werden dabei nicht verändert. „Container vor Backup stoppen“ ist standardmäßig an –
das stoppt beim Backup kurz die Container, deren Daten gesichert werden; zum ersten Testen in den Einstellungen abschalten.

## 4. Aktualisieren

Nach jedem Merge nach `dev` baut GitHub ein neues `:dev`-Image. *Docker → unraid-backup-manager-dev → Force update*
(bzw. „Check for updates“).

## 5. Wieder entfernen

Container löschen, Ordner `/mnt/user/appdata/unraid-backup-dev` löschen. Die angelegten Backup-Repositories liegen in deinem Ziel
(Ordner `unraid-backup-restic`) und bleiben, bis du sie löschst.
