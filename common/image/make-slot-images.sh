#!/bin/sh
# Pad the system squashfs into the 512 MiB A/B slot image and, for boards whose
# kernel lives in its own slot (x86), build the 32 MiB kernel slot image.
# Both the Buildroot and the Debian builds call this.
#
# Usage: make-slot-images.sh <images-dir> [<kernel-dir>]
#
# <images-dir> holds rootfs.squashfs; system.img (and kernel.img when a
# <kernel-dir> is given) are written next to it. <kernel-dir> holds the kernel
# and, if the build has one, its initrd.
set -eu
umask 022

images=${1:?missing images directory}
kernel_dir=${2:-}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"

if [ -n "$kernel_dir" ]; then
    chmod 755 "$kernel_dir"
    # U-Boot's squashfs reader supports gzip but not zstd, and GRUB's reads
    # gzip as well. The system root remains zstd compressed; only the small
    # kernel-slot filesystem uses gzip. mksquashfs uses SOURCE_DATE_EPOCH for
    # its creation time and clamps file timestamps. Supplying explicit
    # timestamp flags as well is an error.
    mksquashfs "$kernel_dir" "$images/kernel.img" -noappend -comp gzip -b 131072 -all-root >/dev/null
    test "$(wc -c < "$images/kernel.img")" -lt $((32 * 1024 * 1024))
    truncate -s 32M "$images/kernel.img"
fi
test "$(wc -c < "$images/rootfs.squashfs")" -lt $((512 * 1024 * 1024))
cp "$images/rootfs.squashfs" "$images/system.img"
truncate -s 512M "$images/system.img"
