#!/bin/sh
# Create the x86 GRUB A/B boot state file: slot A good, slot B bad, no trial.
#
# Usage: grub-env.sh <grubenv-file>
# HOST_DIR holds bin/grub-editenv (/usr if unset).
set -eu
umask 022

file=${1:?missing grubenv path}
tool=${HOST_DIR:-/usr}/bin/grub-editenv
"$tool" "$file" create
"$tool" "$file" set ORDER='A B' A_OK=1 B_OK=0 A_TRY=0 B_TRY=0
