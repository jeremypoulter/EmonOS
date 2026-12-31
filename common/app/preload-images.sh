#!/bin/sh
# Buildroot post-build hook: install the application stack into the target and
# build the data image (common/image/make-data-image.sh, shared with Debian).
set -eu
umask 022

target_dir=${1:?Buildroot did not pass TARGET_DIR}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"
external_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)

# Incremental Buildroot output retains files produced by earlier post-build
# hooks. Do not accidentally put the old archive back into a system slot.
rm -f "$target_dir/opt/emonos/preload/images.tar" \
    "$target_dir/opt/emonos/preload/images.tar.sha256"
if grep -qx 'BR2_aarch64=y' "$BR2_CONFIG"; then
    platform=linux/arm64
elif grep -qx 'BR2_x86_64=y' "$BR2_CONFIG"; then
    platform=linux/amd64
else
    echo "unsupported EmonOS preload architecture" >&2
    exit 1
fi


# The Docker the image ships, from Buildroot's package build directory: the
# unpacked image store has to be built by the same Docker series.
docker_build=$(find "$BUILD_DIR" -maxdepth 1 -type d -name 'docker-engine-*' | sort | head -n 1)
test -n "$docker_build" || { echo "docker-engine is not built" >&2; exit 1; }
TARGET_DOCKER_VERSION=${docker_build##*/docker-engine-}
export TARGET_DOCKER_VERSION

"$external_dir/app/install-app.sh" "$target_dir"
# Buildroot has no systemctl on the host: enable the units from the shared preset.
"$external_dir/app/enable-units.sh" "$target_dir"
PLATFORM=$platform "$external_dir/image/make-data-image.sh" \
    "$target_dir" "$BINARIES_DIR/data.ext4" "$BUILD_DIR/emonos-data"
