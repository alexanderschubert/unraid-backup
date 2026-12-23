profile_unraidrescue() {
	profile_standard
	profile_abbrev="ubrescue"
	title="Unraid Backup Manager Rescue"
	desc="Bootbares Rettungssystem: Unraid-Backups per Web-GUI wiederherstellen."
	arch="x86_64"
	kernel_flavors="lts"
	kernel_cmdline="unionfs_size=2048M console=tty0 console=ttyS0,115200"
	apks="$apks python3 tar zstd pigz util-linux e2fsprogs xfsprogs btrfs-progs ntfs-3g exfatprogs
		dosfstools cifs-utils nfs-utils samba-client age rsync parted sfdisk iproute2 ethtool
		eudev udev-init-scripts udev-init-scripts-openrc
		xorg-server xinit xf86-input-libinput xf86-video-vesa xf86-video-fbdev
		mesa-dri-gallium mesa-egl mesa-gbm openbox firefox font-dejavu setxkbmap xset dbus openssh-client tzdata icu-data-full"
	apkovl="genapkovl-unraidrescue.sh"
}
