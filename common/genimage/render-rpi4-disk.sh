#!/bin/sh
# Print the Pi disk recipe for a partition table type to standard output.
#
# Usage: render-rpi4-disk.sh gpt|hybrid
set -eu

type=${1:?missing partition table type (gpt or hybrid)}
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
case $type in
gpt) mbr_line=/@MBR_TYPE@/d ;;
hybrid) mbr_line='s/@MBR_TYPE@/partition-type = 0xC/' ;;
*) echo "unknown partition table type: $type" >&2; exit 1 ;;
esac
sed -e "$mbr_line" -e "s/@PARTITION_TABLE_TYPE@/$type/" "$here/rpi4-disk.cfg.in"
