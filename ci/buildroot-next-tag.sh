#!/usr/bin/env bash
# Print the newest Buildroot release tag (YYYY.MM or YYYY.MM.N, no -rc) that the
# pinned buildroot submodule does not yet contain, or print nothing when the pin
# is already current. Used by .github/workflows/buildroot-bump.yml (#69).
#
# Usage: ci/buildroot-next-tag.sh [submodule-dir]
set -euo pipefail

dir=${1:-buildroot}
url=$(git -C "$dir" remote get-url origin)

latest=$(git ls-remote --tags --refs "$url" '*' |
    sed 's#.*refs/tags/##' |
    grep -E '^[0-9]{4}\.[0-9]{2}(\.[0-9]+)?$' |
    sort -V | tail -n1)
test -n "$latest" || { echo "no release tags found at $url" >&2; exit 1; }

# A shallow submodule clone cannot answer ancestry questions, so deepen it.
if [ "$(git -C "$dir" rev-parse --is-shallow-repository)" = true ]; then
    git -C "$dir" fetch --quiet --filter=blob:none --unshallow origin
fi

# The pin may be a tag or a snapshot between tags. It is current when the newest
# tag's commit is already part of the pinned history.
git -C "$dir" fetch --quiet --depth 1 origin "refs/tags/$latest:refs/tags/$latest" 2>/dev/null ||
    git -C "$dir" fetch --quiet --tags origin
if git -C "$dir" merge-base --is-ancestor "$latest^{commit}" HEAD 2>/dev/null; then
    exit 0
fi
echo "$latest"
