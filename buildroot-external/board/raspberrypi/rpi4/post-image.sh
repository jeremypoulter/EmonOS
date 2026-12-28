#!/bin/bash
set -euo pipefail
umask 022

BOARD_DIR=$(dirname "$0")
# meta holds KEY=VALUE lines, not all of them shell-safe: read only the key needed.
PARTITION_TABLE_TYPE=$(sed -n 's/^PARTITION_TABLE_TYPE=//p' "${BOARD_DIR}/meta")
COMMON_DIR=$(CDPATH='' cd -- "${BOARD_DIR}/../../../../common" && pwd)
GENIMAGE_TMP="${BUILD_DIR}/genimage.tmp"
ROOTPATH_TMP=$(mktemp -d)
trap 'rm -rf "$ROOTPATH_TMP"' EXIT

files=("bcm2711-rpi-4-b.dtb" "Image")
for file in "${BINARIES_DIR}"/rpi-firmware/*; do
    name=$(basename "$file")
    # config.txt and each slot's cmdline.txt come from the shared boot script.
    [ "$name" = cmdline.txt ] || [ "$name" = config.txt ] && continue
    cp -aT "$file" "${BINARIES_DIR}/${name}"
    files+=("${name}")
done

# The boot payload is the firmware, kernel and device tree; the shared script
# adds config.txt, each slot's cmdline.txt and the tryboot control partition.
payload=$(mktemp -d)
trap 'rm -rf "$ROOTPATH_TMP" "$payload"' EXIT
for name in "${files[@]}"; do
    cp -a "${BINARIES_DIR}/${name}" "$payload/"
done
"${COMMON_DIR}/image/rpi-boot-images.sh" "$payload" "${BOARD_DIR}/config.txt" "$BINARIES_DIR"

"${COMMON_DIR}/genimage/render-rpi4-disk.sh" "${PARTITION_TABLE_TYPE}" > "${BINARIES_DIR}/genimage.cfg"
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
