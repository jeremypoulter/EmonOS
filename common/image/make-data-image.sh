#!/bin/sh
# Build the data partition image: the RAUC slot status, the empty application
# state directories and the locked application container images, already
# unpacked into Docker's own data root (/docker), so first boot only starts the
# stack instead of writing 1.2 GB through `docker load` (#97). Both the
# Buildroot and the Debian builds call this.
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
#   TARGET_DOCKER_VERSION  Docker version the image ships (its major.minor
#              must match the pinned build engine, docker-engine.lock)
#   EMONOS_PRELOAD  "store" (default): ship the unpacked Docker store. This
#              builds a private dockerd and needs root; when not root it
#              re-runs itself as root in a privileged sibling of the builder
#              container (the Docker socket is already mounted for pulls).
#              "archive": ship images.tar for `docker load` on first boot
#              (slow, no root or privilege needed).
#   EMONOS_BUILDER_IMAGE  image for that sibling (default: the image of this
#              container)
#   EMONOS_STAGE_SIZE  size of the RAM-backed staging area, default 6g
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

preload=${EMONOS_PRELOAD:-store}
case $preload in store | archive) ;; *)
    echo "EMONOS_PRELOAD must be store or archive, got '$preload'" >&2
    exit 1 ;;
esac

if [ "$preload" = store ] && [ "$(id -u)" != 0 ]; then
    # The store needs real root (see build-docker-store.sh), so run the whole
    # build, including mkfs from the unpacked tree, in a privileged sibling that
    # shares this container's mounts, then hand the output back.
    command -v docker >/dev/null || { echo "Docker is required to build the image store" >&2; exit 1; }
    builder=${EMONOS_BUILDER_IMAGE:-$(docker inspect --format '{{.Config.Image}}' "$(hostname)")}
    test -n "$builder" || { echo "set EMONOS_BUILDER_IMAGE: cannot find this container's image" >&2; exit 1; }
    exec docker run --rm --privileged --user 0:0 --volumes-from "$(hostname)" \
        --workdir "$PWD" \
        --env PLATFORM="$platform" --env HOST_DIR="$host" \
        --env SOURCE_DATE_EPOCH --env TARGET_DOCKER_VERSION \
        --env EMONOS_PRELOAD --env EMONOS_STAGE_SIZE \
        --env EMONOS_OWNER="$(id -u):$(id -g)" \
        "$builder" sh "$here/make-data-image.sh" "$target" "$image" "$stage"
fi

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

# In store mode the staging area is a tmpfs: the Docker store needs a
# filesystem that supports overlay2's whiteouts and trusted xattrs (a build
# container's overlayfs does not), and it keeps 1.4 GB of small files off the
# build disk. It is unmounted again on exit.
rm -rf "$stage"
mkdir -p "$stage"
work=$(mktemp -d)
cleanup() {
    if mountpoint -q "$stage"; then umount "$stage"; fi
    rm -rf "$work"
    # Hand root-made output back to the user whose container started this.
    if [ -n "${EMONOS_OWNER:-}" ]; then
        chown "$EMONOS_OWNER" "$image" "$stage" 2>/dev/null || true
    fi
}
# shellcheck disable=SC2154 # status is set inside the trap's own command string.
trap 'status=$?; trap - EXIT; cleanup; exit "$status"' EXIT
if [ "$preload" = store ]; then
    mount -t tmpfs -o "size=${EMONOS_STAGE_SIZE:-6g},mode=0755" tmpfs "$stage"
fi
mkdir -p "$stage/preload" "$stage/redis" "$stage/rauc" \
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
docker save -o "$work/images.raw.tar" "$@"
python3 "$app/canonicalize-docker-archive.py" "$work/images.raw.tar" "$work/images.tar" "$SOURCE_DATE_EPOCH"
rm -f "$work/images.raw.tar"
if [ "$preload" = archive ]; then
    mv "$work/images.tar" "$stage/preload/images.tar"
    sha256sum "$stage/preload/images.tar" | awk '{print $1}' > "$stage/preload/images.tar.sha256"
else
    "$here/build-docker-store.sh" "$work/images.tar" "$stage/docker" "$stage/preload/store.manifest"
    # The completion marker emonos-preload and emonos-health look for. It names
    # the manifest, so a store from a different build is not mistaken for this one.
    sha256sum "$stage/preload/store.manifest" | awk '{print $1}' > "$stage/.preload.done"
fi

# mke2fs copies inode timestamps from the staging tree. Nothing may be later
# than the pinned source epoch.
# Only clamp: files inside the Docker store's layers keep their archive times.
find "$stage" -depth -newermt "@$SOURCE_DATE_EPOCH" -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"

# Fingerprints of the staged tree, so two builds that give different images can
# be compared from their logs (the Buildroot CI rebuilds and compares).
if [ "$preload" = store ]; then
    python3 -I "$here/fingerprint-tree.py" "$stage"
fi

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
    # Own everything we staged as root, but not the Docker store: its layer
    # files carry the owners the images were built with (www-data, redis, ...).
    (cd "$1" && find . -path ./docker -prune -o -exec chown -h 0:0 {} +)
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
