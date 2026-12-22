#!/bin/sh
# Startet Unraid Backup Manager im Rescue-Modus auf einem beliebigen Linux-Live-System (Python 3 + tar nötig).
# Aufruf:  sh run-rescue.sh        (optional: UB_PASSWORD=geheim sh run-rescue.sh)
DIR="$(cd "$(dirname "$0")" && pwd)"
export UB_MODE=rescue UB_PORT="${UB_PORT:-8787}" UB_CONFIG_DIR="${UB_CONFIG_DIR:-/tmp/ub-config}" UB_DEST="${UB_DEST:-/mnt/ub/backup}"
mkdir -p "$UB_CONFIG_DIR" /mnt/ub
[ -d /opt/ub-bin ] && export PATH="/opt/ub-bin:$PATH"   # restic, rclone (im ISO mitgeliefert)
ip link set lo up 2>/dev/null   # Loopback für den lokalen Kiosk-Browser
for n in /sys/class/net/*; do
  i="$(basename "$n")"; [ "$i" = lo ] && continue
  ip link set "$i" up 2>/dev/null
  command -v udhcpc >/dev/null && udhcpc -i "$i" -n -q >/dev/null 2>&1 || dhclient "$i" >/dev/null 2>&1
done
IPS="$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | tr '\n' ' ')"
echo "=============================================="
echo " Unraid Backup Manager Rescue"
for ip in $IPS; do echo "   -> http://$ip:$UB_PORT"; done
echo "=============================================="
[ -w /etc/issue ] && printf '\n  Unraid Backup Manager Rescue – im Browser öffnen:\n%s\n\n' "$(for ip in $IPS; do echo "    http://$ip:$UB_PORT"; done)" > /etc/issue
exec python3 "$DIR/server.py"
