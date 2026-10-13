profile_unraidrescue() {
	profile_standard
	profile_abbrev="ubrescue"
	title="Unraid Backup Rescue"
	desc="Bootbares Rettungssystem: Unraid-Backups per Web-GUI wiederherstellen."
	arch="x86_64"
	kernel_flavors="lts"
	apks="$apks python3 tar zstd pigz util-linux e2fsprogs xfsprogs btrfs-progs ntfs-3g exfatprogs
		dosfstools cifs-utils nfs-utils samba-client rsync parted sfdisk iproute2 ethtool"
	apkovl="genapkovl-unraidrescue.sh"
}
