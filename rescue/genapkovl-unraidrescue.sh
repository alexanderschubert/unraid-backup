#!/bin/sh -e
# Erzeugt das apkovl (Overlay) für das Rescue-ISO. Wird von mkimage.sh aufgerufen.
# Erwartet UB_SRC = Pfad zum Verzeichnis "app/" dieses Projekts.
HOSTNAME="$1"
[ -n "$HOSTNAME" ] || { echo "usage: $0 hostname"; exit 1; }
: "${UB_SRC:?UB_SRC nicht gesetzt}"

cleanup() { rm -rf "$tmp"; }
makefile() { OWNER="$1"; PERMS="$2"; FILENAME="$3"; cat > "$FILENAME"; chown "$OWNER" "$FILENAME"; chmod "$PERMS" "$FILENAME"; }
rc_add() { mkdir -p "$tmp"/etc/runlevels/"$2"; ln -sf /etc/init.d/"$1" "$tmp"/etc/runlevels/"$2"/"$1"; }

tmp="$(mktemp -d)"
trap cleanup EXIT

mkdir -p "$tmp"/etc/apk "$tmp"/etc/local.d "$tmp"/opt
echo "unraid-rescue" | makefile root:root 0644 "$tmp"/etc/hostname

makefile root:root 0644 "$tmp"/etc/apk/world <<APKS
alpine-base
python3
tar
zstd
pigz
util-linux
e2fsprogs
xfsprogs
btrfs-progs
ntfs-3g
exfatprogs
dosfstools
cifs-utils
nfs-utils
samba-client
rsync
iproute2
APKS

cp -r "$UB_SRC" "$tmp"/opt/unraid-backup
chmod 755 "$tmp"/opt/unraid-backup/run-rescue.sh

makefile root:root 0755 "$tmp"/etc/local.d/10-unraid-backup.start <<'START'
#!/bin/sh
( sh /opt/unraid-backup/run-rescue.sh > /var/log/unraid-backup.log 2>&1 & )
START

rc_add devfs sysinit
rc_add dmesg sysinit
rc_add mdev sysinit
rc_add hwdrivers sysinit
rc_add modloop sysinit

rc_add hwclock boot
rc_add modules boot
rc_add sysctl boot
rc_add hostname boot
rc_add bootmisc boot
rc_add syslog boot

rc_add local default

rc_add mount-ro shutdown
rc_add killprocs shutdown
rc_add savecache shutdown

tar -c -C "$tmp" etc opt | gzip -9n > "$HOSTNAME".apkovl.tar.gz
