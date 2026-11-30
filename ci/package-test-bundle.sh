#!/bin/sh
# Collect what the shared test workflow needs from one finished build.
#
# Usage: ci/package-test-bundle.sh <target> <build-dir> <dest-dir>
#
# <build-dir> is the build output for one variant and target (for example
# output/x86-64-vm for Buildroot or output/debian/x86-64-vm for Debian). The
# destination has the same layout for every variant, so the tests never need to
# know which build produced it:
#
#   images/            disk image(s), update bundle, checksum and test firmware
#   target/            the two root filesystem files the host-side checks read
#   fixtures/          A/B update bundles, added by the build workflow
#
# tests/ expects this tree at output/<target>/ (target/etc/rauc/keyring.pem and
# target/usr/lib/emonos/version are read, and the host rauc is linked in).
set -eu

target=${1:?usage: ci/package-test-bundle.sh <target> <build-dir> <dest-dir>}
build=${2:?missing build directory}
dest=${3:?missing destination directory}

images="$build/images"
mkdir -p "$dest/images" "$dest/target/etc/rauc" "$dest/target/usr/lib/emonos" "$dest/fixtures"

copy_if_present() {
    if test -e "$images/$1"; then
        cp --reflink=auto --sparse=always -L "$images/$1" "$dest/images/$1"
    fi
}

case "$target" in
    x86-64-vm)
        files='emonos-x86-64-vm.img emonos-x86-64-vm.raucb emonos-x86-64-vm.raucb.sha256 OVMF.fd kernel.img system.img'
        ;;
    rpi4)
        files='emonos-rpi4.img emonos-rpi4.raucb emonos-rpi4.raucb.sha256 bootstate.img kernel.img system.img'
        ;;
    *)
        echo "unknown target: $target" >&2
        exit 2
        ;;
esac
for file in $files; do
    copy_if_present "$file"
done

# Buildroot bundles are written by Buildroot's rauc, which is newer than the
# distribution's, so ship it (and its private libraries) for the host checks.
# Debian has no host/ tree; the test workflow uses the runner's rauc instead.
if test -x "$build/host/bin/rauc"; then
    mkdir -p "$dest/host/bin" "$dest/host/lib"
    cp -L "$build/host/bin/rauc" "$dest/host/bin/rauc"
    find "$build/host/lib" -maxdepth 1 \( -type f -o -type l \) -name '*.so*' \
        -exec cp -aL {} "$dest/host/lib/" \;
fi

# -L: Debian presents work/rootfs as target/ through a symlink.
cp -L "$build/target/etc/rauc/keyring.pem" "$dest/target/etc/rauc/keyring.pem"
cp -L "$build/target/usr/lib/emonos/version" "$dest/target/usr/lib/emonos/version"
