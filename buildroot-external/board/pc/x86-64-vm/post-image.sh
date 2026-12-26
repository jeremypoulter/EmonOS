#!/bin/sh
set -eu
umask 022

BOARD_DIR=$(dirname "$0")
COMMON_DIR=$(CDPATH='' cd -- "${BOARD_DIR}/../../../../common" && pwd)

# Buildroot's GRUB package already created bootx64.efi in this tree. The
# board hook supplies only the runtime configuration and partition image.
test -f "${BINARIES_DIR}/efi-part/EFI/BOOT/bootx64.efi"
cp "${BOARD_DIR}/grub.cfg.in" "${BINARIES_DIR}/efi-part/EFI/BOOT/grub.cfg"
HOST_DIR="${HOST_DIR}" "${COMMON_DIR}/image/grub-env.sh" "${BINARIES_DIR}/efi-part/EFI/BOOT/grubenv"
find "${BINARIES_DIR}/efi-part/EFI" -depth -print0 |
    xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
cp "${BOARD_DIR}/genimage.cfg.in" "${BINARIES_DIR}/genimage.cfg"
"${COMMON_DIR}/genimage/prepare-images.sh" "$BOARD_DIR" bzImage

support/scripts/genimage.sh -c "${BINARIES_DIR}/genimage.cfg"
"${COMMON_DIR}/ota/bundle.sh" x86-64-vm
