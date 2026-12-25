#!/bin/bash
# Validate the Renovate configuration with the same validator version the Renovate
# workflow uses (called from there and from CI). Bump the version in this one place.
set -euo pipefail
cd "$(dirname "$0")/.."
exec npx --yes --package renovate@45 -- renovate-config-validator .github/renovate-global.json renovate.json
