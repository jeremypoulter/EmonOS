#!/bin/sh
set -eu
umask 022

test -n "${1:?missing board directory}"
kernel_file=${2:?missing kernel image name}
images=${BINARIES_DIR:?missing BINARIES_DIR}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"
external_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
# kernel_file "-" selects a board that supplies its own boot slots and disk
# recipe (the Pi tryboot layout): only the system image is prepared here.
kernel_dir=
if [ "$kernel_file" != - ]; then
    kernel_dir=$(mktemp -d)
    trap 'rm -rf "$kernel_dir"' EXIT
    cp "$images/$kernel_file" "$kernel_dir/$kernel_file"
fi
"$external_dir/image/make-slot-images.sh" "$images" "$kernel_dir"

if [ "$kernel_file" = - ]; then
    exit 0
fi

# Truncating an existing 8 MiB file does not erase a previous environment.
# Always start from an empty slot so incremental and clean builds agree.
rm -f "$images/bootstate.img"
truncate -s 8M "$images/bootstate.img"

# The two board hooks write their boot-filesystem recipe and the start of the
# disk recipe; append the same six A/B/data partitions to both.
cat "$external_dir/genimage/partitions-os.cfg.in" >> "$images/genimage.cfg"
printf '}\n' >> "$images/genimage.cfg"
