#!/bin/sh
# Enable EmonOS's own units in a target tree without systemctl, from the same
# preset file the Debian build applies with `systemctl preset-all`.
#
# Usage: enable-units.sh <target-dir>
#
# For every `enable <pattern>` line in 10-emonos.preset, each matching unit file
# in <target>/etc/systemd/system or <target>/usr/lib/systemd/system gets a
# symlink in the .wants directory of each WantedBy= target in its [Install]
# section.
set -eu

target=${1:?missing target directory}
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
preset=$here/rootfs-overlay/usr/lib/systemd/system-preset/10-emonos.preset

sed -n 's/^enable[[:space:]]\{1,\}\([^[:space:]]\{1,\}\).*/\1/p' "$preset" |
while IFS= read -r pattern; do
    for dir in "$target/etc/systemd/system" "$target/usr/lib/systemd/system"; do
        for unit in "$dir"/$pattern; do
            [ -f "$unit" ] || continue
            name=$(basename "$unit")
            case $dir in
            */etc/systemd/system) link=../$name ;;
            *) link=/usr/lib/systemd/system/$name ;;
            esac
            sed -n 's/^WantedBy=//p' "$unit" | tr ' ' '\n' | while IFS= read -r wanted; do
                [ -n "$wanted" ] || continue
                mkdir -p "$target/etc/systemd/system/$wanted.wants"
                ln -sf "$link" "$target/etc/systemd/system/$wanted.wants/$name"
            done
        done
    done
done
