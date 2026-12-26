#!/bin/sh
# Build the three FAT images of the Raspberry Pi tryboot layout from a boot
# payload. Both the Buildroot and the Debian builds call this, so the boot
# control state, the per-slot command lines and the sizes exist once.
#
# Usage: rpi-boot-images.sh <payload-dir> <config.txt> <output-dir>
#
# <payload-dir> holds the firmware, kernel, device trees (and initrd, if the
# build has one): everything except config.txt and cmdline.txt. Writes
# boot-a.vfat, boot-b.vfat and control.vfat to <output-dir>. Partition 1 is the
# control partition (autoboot.txt), partitions 2 and 3 are the self-contained
# A and B boot slots (Docs/rpi-tryboot-ab.md).
#
# Optional environment:
#   HOST_DIR  directory whose bin/ and sbin/ hold mkfs.vfat and mcopy
#             (Buildroot's host tree); the build host's tools are used if unset
#   EMONOS_CMDLINE_BASE  command line before the slot is added
set -eu
umask 022

payload=${1:?missing boot payload directory}
config=${2:?missing config.txt}
out=${3:?missing output directory}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cmdline_tool=$here/../app/rootfs-overlay/usr/libexec/emonos-cmdline
[ -z "${HOST_DIR:-}" ] || PATH=$HOST_DIR/bin:$HOST_DIR/sbin:$PATH

# The cgroup option: the firmware keeps the device tree's cgroup_disable=memory
# when it merges cmdline.txt, so Docker memory limits need cgroup_enable=memory.
# panic=10, the kernel hang-to-panic options and the watchdog (config.txt)
# return a failed trial slot to the committed one. systemd.condition-first-boot
# is dropped once emonos-persist records the machine ID in the slot.
base_cmdline=${EMONOS_CMDLINE_BASE:-'console=ttyS0,115200 earlycon=bcm2835aux,mmio32,0xfe215040 8250.nr_uarts=1 rootfstype=squashfs rootwait=30 ro panic=10 cgroup_enable=memory systemd.condition-first-boot=true'}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"

for slot in A B; do
    lower=$(printf '%s' "$slot" | tr AB ab)
    case $slot in
    A) volid=454d4f41 ;;
    B) volid=454d4f42 ;;
    esac
    dir=$work/boot-$lower
    mkdir -p "$dir"
    cp -a "$payload/." "$dir/"
    cp "$config" "$dir/config.txt"
    printf '%s\n' "$base_cmdline" > "$dir/cmdline.txt"
    "$cmdline_tool" "$dir/cmdline.txt" --slot "$slot"
    find "$dir" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
    # 64 MiB: the firmware set is about half that. Fail rather than truncate.
    test "$(du -sb "$dir" | cut -f1)" -lt $((56 * 1024 * 1024))
    rm -f "$out/boot-$lower.vfat"
    truncate -s 64M "$out/boot-$lower.vfat"
    # mkfs.vfat -n would stamp the label entry with the current time, which makes
    # the image differ between builds; mlabel writes it without a timestamp.
    mkfs.vfat -F 32 -i "$volid" "$out/boot-$lower.vfat" >/dev/null
    mlabel -i "$out/boot-$lower.vfat" "::BOOT$slot"
    mcopy -s -p -m -i "$out/boot-$lower.vfat" "$dir"/* ::
done

# Control partition. Factory state: A is committed and no trial is pending.
# Slot B holds a copy of A until the first update; RAUC reports it bad, as the
# GRUB boot state does on x86.
ctl=$work/control
mkdir -p "$ctl"
printf '%s\n' '[all]' 'tryboot_a_b=1' 'boot_partition=2' '[tryboot]' 'boot_partition=2' > "$ctl/autoboot.txt"
: > "$ctl/emonos-bad-B"
find "$ctl" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
rm -f "$out/control.vfat"
truncate -s 16M "$out/control.vfat"
mkfs.vfat -F 16 -i 454d4f43 "$out/control.vfat" >/dev/null
mlabel -i "$out/control.vfat" ::EMONCTL
mcopy -s -p -m -i "$out/control.vfat" "$ctl"/* ::
