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


"$external_dir/app/install-app.sh" "$target_dir"
# Buildroot has no systemctl on the host: enable the units from the shared preset.
"$external_dir/app/enable-units.sh" "$target_dir"
PLATFORM=$platform "$external_dir/image/make-data-image.sh" \
    "$target_dir" "$BINARIES_DIR/data.ext4" "$BUILD_DIR/emonos-data"
