#!/bin/bash
set -euo pipefail
umask 022

BOARD_DIR=$(dirname "$0")
COMMON_DIR=$(CDPATH='' cd -- "${BOARD_DIR}/../../../../common" && pwd)
GENIMAGE_TMP="${BUILD_DIR}/genimage.tmp"
ROOTPATH_TMP=$(mktemp -d)
trap 'rm -rf "$ROOTPATH_TMP"' EXIT

files=("bcm2711-rpi-4-b.dtb" "Image")
for file in "${BINARIES_DIR}"/rpi-firmware/*; do
    name=$(basename "$file")
    # Each boot partition gets its own cmdline.txt, generated below.
    [ "$name" = cmdline.txt ] && continue
    cp -aT "$file" "${BINARIES_DIR}/${name}"
    files+=("${name}")
done

# Firmware package install stamps do not track changes to the board config.
# Refresh it on every image assembly, after copying the firmware payload.
cp "${BOARD_DIR}/config.txt" "${BINARIES_DIR}/config.txt"

# Pi 4 and 5 A/B uses the firmware's tryboot support (autoboot.txt), so there is
# no U-Boot. Partition 1 holds only autoboot.txt; partitions 2 and 3 are the
# self-contained A and B boot slots. Factory state: A committed, no trial.
printf '[all]\ntryboot_a_b=1\nboot_partition=2\n[tryboot]\nboot_partition=2\n' \
    > "${BINARIES_DIR}/autoboot.txt"
# Slot B holds a copy of A until the first update; RAUC reports it bad, as the
# GRUB boot state does on x86 and as the Debian Pi image does.
: > "${BINARIES_DIR}/emonos-bad-B"
# The firmware keeps the DTB's hard-coded cgroup_disable=memory when it merges
# cmdline.txt, so cgroup_enable=memory is needed for Docker memory limits.
# panic=10, the kernel hang-to-panic options and the watchdog (config.txt) return
# a failed trial slot to the committed one. systemd.condition-first-boot is
# dropped once emonos-persist records the machine ID in the slot.
base_cmdline='console=ttyS0,115200 earlycon=bcm2835aux,mmio32,0xfe215040 8250.nr_uarts=1 rootfstype=squashfs rootwait=30 ro panic=10 cgroup_enable=memory systemd.condition-first-boot=true'
for slot in A B; do
    lower=$(printf '%s' "$slot" | tr AB ab)
    printf '%s\n' "$base_cmdline" > "${BINARIES_DIR}/cmdline-${lower}.txt"
    "${COMMON_DIR}/app/rootfs-overlay/usr/libexec/emonos-cmdline" \
        "${BINARIES_DIR}/cmdline-${lower}.txt" --slot "$slot"
done

for name in "${files[@]}"; do
    find "${BINARIES_DIR}/${name}" -depth -print0 |
        xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
done

while IFS= read -r line; do
    if [ "$line" = "#BOOT_FILES#" ]; then
        printf '\t\t\t"%s",\n' "${files[@]}"
    else
        printf '%s\n' "$line"
    fi
done < "${BOARD_DIR}/genimage.cfg.in" > "${BINARIES_DIR}/genimage.cfg"
"${COMMON_DIR}/genimage/prepare-images.sh" "$BOARD_DIR" -
rm -rf "${GENIMAGE_TMP}"
genimage \
    --rootpath "${ROOTPATH_TMP}" \
    --tmppath "${GENIMAGE_TMP}" \
    --inputpath "${BINARIES_DIR}" \
    --outputpath "${BINARIES_DIR}" \
    --config "${BINARIES_DIR}/genimage.cfg"
# One bundle image serves both slots; the bundle hook stamps the slot name,
# root PARTUUID and machine ID into the target slot's cmdline.txt after install.
cp --sparse=always "${BINARIES_DIR}/boot-a.vfat" "${BINARIES_DIR}/kernel.img"
"${COMMON_DIR}/ota/bundle.sh" rpi4
