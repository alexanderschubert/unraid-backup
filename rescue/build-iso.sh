#!/bin/sh
# Baut das bootbare Rescue-ISO (Alpine Linux + Unraid Backup) mit Docker.
# Läuft auf jedem Rechner mit Docker (Linux/macOS/Windows-WSL). Dauer ca. 5–15 Min.
# Ergebnis: rescue/out/alpine-ubrescue-*.iso  ->  einfach auf den Ventoy-Stick kopieren.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
mkdir -p "$HERE/out"
docker run --rm --platform linux/amd64 -v "$ROOT:/src:ro" -v "$HERE/out:/out" alpine:3.20 sh -ec '
  apk add --no-cache alpine-sdk alpine-conf apk-tools xorriso squashfs-tools mtools dosfstools \
      syslinux grub grub-efi git sudo >/dev/null
  adduser -D -G abuild build && echo "build ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/build
  su build -c "abuild-keygen -i -a -n"
  su build -c "git clone -q --depth 1 --branch 3.20-stable https://gitlab.alpinelinux.org/alpine/aports.git /home/build/aports"
  cp /src/rescue/mkimg.unraidrescue.sh /src/rescue/genapkovl-unraidrescue.sh /home/build/aports/scripts/
  chown build /home/build/aports/scripts/*unraidrescue.sh
  mkdir -p /home/build/iso && chown build /home/build/iso
  su build -c "cd /home/build/aports/scripts && UB_SRC=/src/app sh ./mkimage.sh --tag 3.20 --outdir /home/build/iso \
      --arch x86_64 --profile unraidrescue \
      --repository https://dl-cdn.alpinelinux.org/alpine/v3.20/main \
      --repository https://dl-cdn.alpinelinux.org/alpine/v3.20/community"
  cp /home/build/iso/*.iso /out/
'
echo "Fertig: $(ls "$HERE"/out/*.iso)"
