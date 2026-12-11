#!/bin/sh
set -eu
umask 022
target=${1:?missing target directory}
directory=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
keys=${EMONOS_RAUC_KEY_DIR:?run make rauc_dev_keys and build via the top-level Makefile}
version=${EMONOS_VERSION:?missing EMONOS_VERSION}
fault=${EMONOS_APP_FAULT:-none}
"$directory/../supervisor/install.sh" "$target"
fault_file="$target/etc/systemd/system/emonos-app.service.d/wp7-fault.conf"
case "$fault" in
    none)
        rm -f "$fault_file"
        rmdir "$(dirname "$fault_file")" 2>/dev/null || true
        ;;
    fail-start)
        mkdir -p "$(dirname "$fault_file")"
        printf '[Service]\nExecStart=\nExecStart=/bin/false\n' > "$fault_file"
        ;;
    *) echo 'Unknown EmonOS application fault' >&2; exit 1 ;;
esac
case "$version" in
    ''|*[!a-zA-Z0-9._+-]*) echo 'Invalid EmonOS version' >&2; exit 1 ;;
esac
if grep -qx 'BR2_x86_64=y' "$BR2_CONFIG"; then
    board=x86-64-vm
    compatible=emonos-x86-64-vm
    bootloader=grub
    options='grubenv=/mnt/boot/EFI/BOOT/grubenv'
    handlers=
elif grep -qx 'BR2_aarch64=y' "$BR2_CONFIG"; then
    board=rpi4
    # The partition layout and boot method are frozen across RAUC updates. Bump
    # the compatible identity when either changes: v2 was U-Boot with a raw
    # bootstate partition; v1 tryboot uses FAT boot slots and autoboot.txt.
    compatible=emonos-rpi4-tryboot-v1
    bootloader=custom
    options=
    handlers='bootloader-custom-backend=/usr/libexec/emonos-rauc-tryboot'
else
    echo 'Unsupported RAUC board' >&2
    exit 1
fi
# Each OS variant has its own compatible string so a bundle built for one
# variant is rejected by the other. Buildroot keeps the historical names.
case "${EMONOS_VARIANT:-buildroot}" in
    buildroot) ;;
    debian) compatible=emonos-debian-${compatible#emonos-} ;;
    *) echo 'Unknown EmonOS variant' >&2; exit 1 ;;
esac
if [ ! -s "$keys/dev-cert.pem" ] || [ ! -s "$keys/dev-key.pem" ]; then
    echo 'Missing RAUC credentials; run make rauc_dev_keys first' >&2
    exit 1
fi
mkdir -p "$target/etc/rauc" "$target/usr/lib/emonos"
install -m 0644 "$keys/dev-cert.pem" "$target/etc/rauc/keyring.pem"
sed -e "s/@COMPATIBLE@/$compatible/" -e "s/@BOOTLOADER@/$bootloader/" \
    -e "s|@BOOTLOADER_OPTIONS@|$options|" -e "s|@HANDLER_OPTIONS@|$handlers|" \
    "$directory/system.conf.in" > "$target/etc/rauc/system.conf"
if [ "$bootloader" = custom ]; then
    # Pi tryboot: the backend edits autoboot.txt on the boot-control partition,
    # which the shared mnt-boot.mount mounts at /mnt/boot. The Pi board overlay
    # supplies the units that point it there and arm the trial reboot.
    mkdir -p "$target/usr/libexec"
    install -m 0755 "$directory/rauc-tryboot-backend" "$target/usr/libexec/emonos-rauc-tryboot"
fi
printf '%s\n' "$version" > "$target/usr/lib/emonos/version"
cat > "$target/usr/lib/os-release" <<EOF
NAME=EmonOS
ID=emonos
VERSION="$version"
VERSION_ID="$version"
PRETTY_NAME="EmonOS $version ($board)"
EOF
ln -sf ../usr/lib/os-release "$target/etc/os-release"
# Consumed by the factory data-image hook only, never copied onto existing
# target data during an update. Both factory slot payloads have this version.
printf '%s\n' "$compatible" > "$target/usr/lib/emonos/compatible"
