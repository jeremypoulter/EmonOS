#!/bin/sh
# Install the application stack definition into a target tree: the compose
# file, the image lock and the environment derived from it, plus the
# directories the units expect, and enable EmonOS's own units. Both the
# Buildroot and Debian builds call this.
#
# Usage: install-app.sh <target-dir>
set -eu
umask 022

target=${1:?missing target directory}
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

mkdir -p "$target/opt/emonos" "$target/mnt/boot"
rm -f "$target/mnt/boot/.keep" # stale from earlier incremental builds
cp "$here/docker-compose.yml" "$here/images.lock" "$target/opt/emonos/"
"$here/images-env.sh" "$here/images.lock" > "$target/opt/emonos/.env"
