#!/bin/sh
set -eu
umask 022
target=${1:?missing target directory}
directory=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
keys=${EMONOS_RAUC_KEY_DIR:?run make rauc_dev_keys and build via the top-level Makefile}
version=${EMONOS_VERSION:?missing EMONOS_VERSION}
fault=${EMONOS_APP_FAULT:-none}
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
handler=
if grep -qx 'BR2_x86_64=y' "$BR2_CONFIG"; then
    board=x86-64-vm
    compatible=emonos-x86-64-vm
    bootloader=grub
    options='grubenv=/mnt/boot/EFI/BOOT/grubenv'
elif grep -qx 'BR2_aarch64=y' "$BR2_CONFIG" && [ "${EMONOS_VARIANT:-buildroot}" = debian ]; then
    # Debian Pi 4/5 boot with the firmware's tryboot A/B, not U-Boot
    # (Docs/rpi-tryboot-ab.md). RAUC has no tryboot backend of its own.
    board=rpi4
    compatible=emonos-rpi4-tryboot-v1
    bootloader=custom
    options=
    handler='bootloader-custom-backend=/usr/libexec/rauc-tryboot-backend'
elif grep -qx 'BR2_aarch64=y' "$BR2_CONFIG"; then
    board=rpi4
    # The shared Pi boot script is frozen across RAUC updates. Bump the
    # compatible identity when the factory boot-state format changes so old
    # single-copy cards cannot install an incompatible redundant-env rootfs.
    compatible=emonos-rpi4-bootstate-v2
    bootloader=uboot
    options='boot-attempts=1\nboot-attempts-primary=1'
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
    -e "s|@BOOTLOADER_OPTIONS@|$options|" "$directory/system.conf.in" > "$target/etc/rauc/system.conf"
# Only the custom bootloader has a handler; drop the empty placeholder line.
if [ -n "$handler" ]; then
    sed -i "s|^@BOOTLOADER_HANDLER@\$|$handler|" "$target/etc/rauc/system.conf"
else
    sed -i '/^@BOOTLOADER_HANDLER@$/d' "$target/etc/rauc/system.conf"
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
