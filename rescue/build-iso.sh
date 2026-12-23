#!/bin/sh
# Baut das bootbare Rescue-ISO (Alpine Linux + Unraid Backup Manager) mit Docker.
# Läuft auf jedem Rechner mit Docker (Linux/macOS/Windows-WSL). Dauer ca. 5–15 Min.
# Zeitzone: Europe/Berlin, abweichend z. B.  UB_TZ=Europe/Vienna sh rescue/build-iso.sh
# Ergebnis: rescue/out/alpine-unraidrescue-*.iso  ->  einfach auf den Ventoy-Stick kopieren.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
mkdir -p "$HERE/out"
docker run --rm --platform linux/amd64 -e UB_TZ="${UB_TZ:-Europe/Berlin}" -v "$ROOT:/src:ro" -v "$HERE/out:/out" alpine:3.20 sh -ec '
  apk add --no-cache alpine-sdk alpine-conf apk-tools xorriso squashfs-tools mtools dosfstools \
      syslinux grub grub-efi git sudo curl bzip2 unzip >/dev/null
  # restic und rclone in festgelegter Version mit Prüfsumme (amd64)
  RESTIC=0.20.0; RCLONE=1.76.1
  mkdir -p /tmp/ub-bin && cd /tmp
  curl -fsSL -o restic.bz2 "https://github.com/restic/restic/releases/download/v$RESTIC/restic_${RESTIC}_linux_amd64.bz2"
  echo "0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7  restic.bz2" | sha256sum -c -
  bunzip2 restic.bz2 && install -m 0755 restic /tmp/ub-bin/restic
  curl -fsSL -o rclone.zip "https://downloads.rclone.org/v$RCLONE/rclone-v$RCLONE-linux-amd64.zip"
  echo "76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31  rclone.zip" | sha256sum -c -
  unzip -j -q rclone.zip "*/rclone" -d /tmp && install -m 0755 /tmp/rclone /tmp/ub-bin/rclone
  chmod 755 /tmp/ub-bin; cd /
  adduser -D -G abuild build && echo "build ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/build
  su build -c "abuild-keygen -i -a -n"
  su build -c "git clone -q --depth 1 --branch 3.20-stable https://gitlab.alpinelinux.org/alpine/aports.git /home/build/aports"
  cp /src/rescue/mkimg.unraidrescue.sh /src/rescue/genapkovl-unraidrescue.sh /home/build/aports/scripts/
  chown build /home/build/aports/scripts/*unraidrescue.sh
  mkdir -p /home/build/iso && chown build /home/build/iso
  su build -c "cd /home/build/aports/scripts && UB_TZ=$UB_TZ UB_SRC=/src/app UB_BIN=/tmp/ub-bin sh ./mkimage.sh --tag 3.20 --outdir /home/build/iso \
      --arch x86_64 --profile unraidrescue \
      --repository https://dl-cdn.alpinelinux.org/alpine/v3.20/main \
      --repository https://dl-cdn.alpinelinux.org/alpine/v3.20/community"
  cp /home/build/iso/*.iso /out/
'
echo "Fertig: $(ls "$HERE"/out/*.iso)"
