#!/bin/sh
# Build the data partition image: the RAUC slot status, the empty application
# state directories and the locked application container images, preloaded as
# an archive. Both the Buildroot and the Debian builds call this.
#
# Usage: make-data-image.sh <target-dir> <output.ext4> <stage-dir>
#
# <target-dir> is the finished root filesystem (read for the RAUC compatible
# string and version). <stage-dir> is scratch space, emptied first.
#
# Environment:
#   PLATFORM   linux/arm64 or linux/amd64 (the container image platform)
#   HOST_DIR   prefix holding sbin/mkfs.ext4 (and e2fsck, resize2fs, tune2fs
#              for the Pi shrink) and, when not run as root, bin/fakeroot;
#              /usr if unset
#   SOURCE_DATE_EPOCH  required, for reproducible output
# On linux/arm64 the image is shrunk to its minimum, as HAOS does: all staged
# files are already in it, and systemd-repart and growfs expand the last
# partition to the card at first boot, before Docker and the preload unit.
# On x86 it stays a 6 GiB sparse file for the VM's direct/snapshot test path.
set -eu
umask 022

target=${1:?missing target directory}
image=${2:?missing output image}
stage=${3:?missing stage directory}
platform=${PLATFORM:?set PLATFORM to linux/arm64 or linux/amd64}
host=${HOST_DIR:-/usr}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
app=$here/../app
lock_file=$app/images.lock

command -v docker >/dev/null || {
    echo "Docker is required on the build host to preload application images" >&2
    exit 1
}
test -x "$host/sbin/mkfs.ext4" || {
    echo "mkfs.ext4 not found under $host/sbin (Buildroot: select host-e2fsprogs)" >&2
    exit 1
}

get() {
    sed -n "s/^$1=//p" "$lock_file"
}

rm -rf "$stage"
mkdir -p "$stage/preload" "$stage/docker" "$stage/redis" "$stage/rauc" \
    "$stage/emoncms/db" "$stage/emoncms/phpfina" "$stage/emoncms/phptimeseries"
for slot in kernel.0 rootfs.0 kernel.1 rootfs.1; do
    printf '[slot.%s]\nbundle.compatible=%s\nbundle.version=%s\nstatus=ok\n\n' \
        "$slot" "$(cat "$target/usr/lib/emonos/compatible")" \
        "$(cat "$target/usr/lib/emonos/version")"
done > "$stage/rauc/central.raucs"

set --
for service in web db redis mqtt; do
    source=$(get "$service.source")
    tag=$(get "$service.local_tag")
    test -n "$source" && test -n "$tag"
    # Docker's classic image store cannot hold both child platforms under one
    # multi-platform index digest. Remove just this reference before selecting
    # the target child; other local tags remain available to docker save.
    docker image rm "$source" >/dev/null 2>&1 || true
    docker pull --platform "$platform" "$source" >/dev/null
    docker tag "$source" "$tag"
    set -- "$@" "$tag"
done
archive=$stage/preload/images.tar
docker save -o "$stage/preload/images.raw.tar" "$@"
python3 "$app/canonicalize-docker-archive.py" \
    "$stage/preload/images.raw.tar" "$archive" "$SOURCE_DATE_EPOCH"
rm -f "$stage/preload/images.raw.tar"
sha256sum "$archive" | awk '{print $1}' > "$archive.sha256"

# mke2fs copies inode timestamps from the staging tree. Keep the whole tree
# at the pinned source epoch, including the Docker archive.
find "$stage" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"

rm -f "$image"
truncate -s 6G "$image"
# The stage is owned by the build user. Make every inode root-owned on every
# host without chowning real host files: directly when already root, otherwise
# under fakeroot.
if [ "$(id -u)" = 0 ]; then
    run_as_root() { "$@"; }
else
    run_as_root() { "$host/bin/fakeroot" -- "$@"; }
fi
# shellcheck disable=SC2016 # Positional arguments expand in the inner sh.
E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" run_as_root sh -c '
    chown -R 0:0 "$1"
    exec "$3" -q -F -L emonos-data \
        -U 8b3f7261-7995-4eac-b12e-8e7356827661 \
        -E root_owner=0:0,hash_seed=8b3f7261-7995-4eac-b12e-8e7356827661,lazy_itable_init=0,lazy_journal_init=0 \
        -d "$1" "$2"
' sh "$stage" "$image" "$host/sbin/mkfs.ext4"

if [ "$platform" = linux/arm64 ]; then
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$host/sbin/e2fsck" -f -y "$image"
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$host/sbin/resize2fs" -M "$image"
    block_count=$("$host/sbin/dumpe2fs" -h "$image" 2>/dev/null | awk '/^Block count:/{print $3}')
    block_size=$("$host/sbin/dumpe2fs" -h "$image" 2>/dev/null | awk '/^Block size:/{print $3}')
    test -n "$block_count" && test -n "$block_size"
    bytes=$((block_count * block_size))
    test "$bytes" -gt 0
    test "$bytes" -lt $((3 * 1024 * 1024 * 1024)) || {
        echo "Shrunk Pi data image is unexpectedly large: $bytes bytes" >&2
        exit 1
    }
    check_time=$(date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M%S)
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$host/sbin/tune2fs" -T "$check_time" "$image"
    truncate -s "$bytes" "$image"
fi
