#!/bin/sh -e
# Erzeugt das apkovl (Overlay) für das Rescue-ISO. Wird von mkimage.sh aufgerufen.
# Erwartet UB_SRC = Pfad zum Verzeichnis "app/" dieses Projekts.
HOSTNAME="$1"
[ -n "$HOSTNAME" ] || { echo "usage: $0 hostname"; exit 1; }
: "${UB_SRC:?UB_SRC nicht gesetzt}"
UB_TZ="${UB_TZ:-Europe/Berlin}"    # Zeitzone für die angezeigten Uhrzeiten

cleanup() { rm -rf "$tmp"; }
makefile() { OWNER="$1"; PERMS="$2"; FILENAME="$3"; cat > "$FILENAME"; chown "$OWNER" "$FILENAME"; chmod "$PERMS" "$FILENAME"; }
rc_add() { mkdir -p "$tmp"/etc/runlevels/"$2"; ln -sf /etc/init.d/"$1" "$tmp"/etc/runlevels/"$2"/"$1"; }

tmp="$(mktemp -d)"
trap cleanup EXIT

mkdir -p "$tmp"/etc/apk "$tmp"/etc/local.d "$tmp"/opt
ln -s "/usr/share/zoneinfo/$UB_TZ" "$tmp"/etc/localtime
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
age
rsync
iproute2
eudev
udev-init-scripts
udev-init-scripts-openrc
xorg-server
xinit
xf86-input-libinput
xf86-video-vesa
xf86-video-fbdev
mesa-dri-gallium
mesa-egl
mesa-gbm
openbox
firefox
font-dejavu
setxkbmap
xset
dbus
openssh-client
tzdata
icu-data-full
APKS

cp -r "$UB_SRC" "$tmp"/opt/unraid-backup
chmod 755 "$tmp"/opt/unraid-backup/run-rescue.sh
# restic und rclone (festgelegte Versionen, vom Build-Skript geprüft heruntergeladen)
if [ -n "$UB_BIN" ] && [ -d "$UB_BIN" ]; then
  mkdir -p "$tmp"/opt/ub-bin
  cp "$UB_BIN"/* "$tmp"/opt/ub-bin/
  chmod 755 "$tmp"/opt/ub-bin/*
fi

makefile root:root 0755 "$tmp"/etc/local.d/10-unraid-backup.start <<START
#!/bin/sh
export TZ="$UB_TZ"
( sh /opt/unraid-backup/run-rescue.sh > /var/log/unraid-backup.log 2>&1 & )
( sh /opt/unraid-backup/kiosk.sh > /var/log/kiosk.log 2>&1 & )
START

rc_add devfs sysinit
rc_add dmesg sysinit
rc_add udev sysinit
rc_add udev-trigger sysinit
rc_add udev-settle sysinit
rc_add modloop sysinit

rc_add hwclock boot
rc_add modules boot
rc_add sysctl boot
rc_add hostname boot
rc_add bootmisc boot
rc_add syslog boot

rc_add udev-postmount default
rc_add dbus default
rc_add local default
rc_add acpid default    # Einschalttaste am Gehäuse fährt sauber herunter

rc_add mount-ro shutdown
rc_add killprocs shutdown
rc_add savecache shutdown

tar -c -C "$tmp" etc opt | gzip -9n > "$HOSTNAME".apkovl.tar.gz
