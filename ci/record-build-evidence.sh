#!/bin/sh
# Collect the evidence the build workflows upload: image and bundle checksums,
# the partition table, and (when present) the Buildroot config, the
# reproducibility record and the RAUC bundle info. Missing inputs are skipped,
# so it can run after a failed build.
#
# Usage: record-build-evidence.sh <target> <build-dir> <output-dir>
set -eu

target=${1:?missing target}
build=${2:?missing build directory}
out=${3:?missing output directory}
mkdir -p "$out"

image=$build/images/emonos-$target.img
if test -f "$image"; then
    sha256sum "$image" > "$out/image.sha256"
    sfdisk -d "$image" > "$out/partitions.sfdisk"
fi
if test -f "$build/.config"; then
    cp "$build/.config" "$out/buildroot.config"
fi
if test -f image-reproducibility.txt; then
    cp image-reproducibility.txt "$out/image-reproducibility.txt"
fi
bundle=$build/images/emonos-$target.raucb
if test -f "$bundle"; then
    sha256sum "$bundle" > "$out/bundle.sha256"
    if command -v rauc > /dev/null; then rauc_bin=$(command -v rauc); else rauc_bin=$build/host/bin/rauc; fi
    if test -x "$rauc_bin" && test -f "$build/target/etc/rauc/keyring.pem"; then
        "$rauc_bin" --keyring="$build/target/etc/rauc/keyring.pem" \
            info --output-format=json "$bundle" > "$out/bundle-info.json" || true
    fi
fi
