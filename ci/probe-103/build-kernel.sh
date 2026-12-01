#!/bin/sh
# Build the probe kernel: the shipped x86-64-vm config plus optional fragments.
# Usage: build-kernel.sh OUTDIR [FRAGMENT...]
set -eu
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
out=$1
shift
version=6.12.47
work=$(mktemp -d)
curl -fsSL "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-$version.tar.xz" | tar -xJ -C "$work"
src=$work/linux-$version
cat "$repo/buildroot-external/board/pc/x86-64-vm/kernel.config" \
    "$repo/buildroot-external/board/common/kernel-container.config" \
    "$repo/buildroot-external/board/common/kernel-rauc.config" \
    "$repo/ci/probe-103/buildroot-fixups.config" "$@" > "$src/.config"
make -C "$src" -s olddefconfig
make -C "$src" -s -j"$(nproc)" bzImage
mkdir -p "$out"
cp "$src/arch/x86/boot/bzImage" "$out/bzImage"
cp "$src/.config" "$out/kernel.config"
