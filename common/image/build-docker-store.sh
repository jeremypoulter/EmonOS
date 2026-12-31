#!/bin/sh
# Load the application images into a fresh Docker data root, as a stopped
# dockerd leaves it, so the device never has to `docker load` on first boot
# (#97: the load wrote 1.2 GB to the SD card in 160-700 s).
#
# Usage: build-docker-store.sh <images.tar> <data-root> <manifest-out>
#
# Must run as root: overlay2 keeps whiteouts as character devices and opaque
# directories as trusted.overlay.* extended attributes. <data-root> should be
# on a filesystem that supports both and can be an overlay2 backing store
# (tmpfs, ext4; not overlayfs): make-data-image.sh puts it on a tmpfs.
# <manifest-out> receives one "<tag> <image ID>" line per loaded tag; the
# device checks the images against it on first boot.
#
# The engine is a pinned static Docker bundle (docker-engine.lock), run as a
# private daemon: own socket, no network setup, classic overlay2 image store
# (the device's Docker keeps overlay2 when it finds this populated overlay2/
# directory in its data root; daemon.json does not pin it). The result is normalised
# by normalize-docker-store.py so repeated builds are byte-identical.
#
# Environment:
#   SOURCE_DATE_EPOCH       required
#   EMONOS_DOCKER_ENGINE_DIR  directory with dockerd, containerd, runc and
#                             docker from the pinned bundle (default
#                             /opt/docker-engine, as in the builder images)
#   TARGET_DOCKER_VERSION   Docker version inside the image; its major.minor
#                           must match the bundle's
set -eu
umask 022

archive=${1:?missing images.tar}
root=${2:?missing data root}
manifest=${3:?missing manifest output}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH}"
: "${TARGET_DOCKER_VERSION:?set TARGET_DOCKER_VERSION to the Docker version installed in the image}"
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
engine=${EMONOS_DOCKER_ENGINE_DIR:-/opt/docker-engine}
lock=$here/docker-engine.lock

test "$(id -u)" = 0 || { echo "build-docker-store.sh must run as root" >&2; exit 1; }
test -x "$engine/dockerd" || {
    echo "no dockerd in $engine: run in a builder image with the pinned Docker bundle" >&2
    exit 1
}

# Docker's store is read forward across releases (an OTA may update Docker),
# but build it with the version the image ships, not a different series.
minor() { printf '%s\n' "$1" | sed -n 's/^\([0-9]*:\)\{0,1\}\([0-9]*\.[0-9]*\)\..*/\2/p'; }
bundle_version=$("$engine/dockerd" --version | sed -n 's/^Docker version \([0-9.]*\),.*/\1/p')
test "$(minor "$bundle_version")" = "$(minor "$TARGET_DOCKER_VERSION")" || {
    echo "build engine is Docker $bundle_version but the image ships $TARGET_DOCKER_VERSION;" \
        "update $lock and the builder Dockerfiles together with the image's Docker" >&2
    exit 1
}
test "$bundle_version" = "$(sed -n 's/^version=//p' "$lock")" || {
    echo "$engine holds Docker $bundle_version, not the version in $lock" >&2
    exit 1
}

state=$(mktemp -d /tmp/emonos-dockerd.XXXXXX)
daemon_pid=
cleanup() {
    if test -n "$daemon_pid" && kill -0 "$daemon_pid" 2>/dev/null; then
        kill "$daemon_pid" 2>/dev/null || true
        wait "$daemon_pid" 2>/dev/null || true
    fi
    rm -rf "$state"
}
trap cleanup EXIT

rm -rf "$root"
mkdir -p "$root" "$state/run"
export PATH="$engine:$PATH"
export DOCKER_HOST="unix://$state/docker.sock"
# The classic overlay2 store, not the containerd image store that new Docker
# 29 installs default to. No bridge or iptables: nothing runs.
dockerd --data-root "$root" --exec-root "$state/run" --pidfile "$state/dockerd.pid" \
    --storage-driver overlay2 --feature containerd-snapshotter=false \
    --iptables=false --ip6tables=false --bridge=none --ip-forward=false \
    --userland-proxy=false --host "$DOCKER_HOST" --log-level warn \
    > "$state/dockerd.log" 2>&1 &
daemon_pid=$!
tries=0
until docker info >/dev/null 2>&1; do
    tries=$((tries + 1))
    if test "$tries" -gt 120 || ! kill -0 "$daemon_pid" 2>/dev/null; then
        cat "$state/dockerd.log" >&2
        echo "private dockerd did not start" >&2
        exit 1
    fi
    sleep 1
done
test "$(docker info --format '{{.Driver}}')" = overlay2 || {
    echo "private dockerd is not using the classic overlay2 store" >&2
    exit 1
}

docker load --quiet --input "$archive" > "$state/loaded"
: > "$manifest"
docker image ls --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' | LC_ALL=C sort > "$manifest"
test -s "$manifest"

kill "$daemon_pid"
wait "$daemon_pid" || true
daemon_pid=
# overlay2 mounts nothing for image layers, but be sure nothing is left.
! grep -q " $root" /proc/mounts || { echo "mounts left under $root" >&2; exit 1; }

python3 -I "$here/normalize-docker-store.py" "$root" "$SOURCE_DATE_EPOCH"
