#!/bin/bash
# Apply the committed branch ruleset (main-ruleset.json) to a repository.
#
# Needs the gh CLI signed in as a repository admin, and jq. Safe to re-run: it
# updates the ruleset of the same name if it exists, else creates it.
#
#   ci/admin/apply-repo-settings.sh [--strict] [--check-name NAME] [--dry-run] [OWNER/REPO]
#
# --strict       require branches to be up to date before merging. Off for
#                EmonOS (long CI, many bump PRs); on for the emoncms-docker fork.
# --check-name   the required status check (default "CI result", the aggregator
#                job in .github/workflows/ci.yml).
# --dry-run      print the ruleset that would be sent and change nothing.
# OWNER/REPO     defaults to the repository of the current directory.
set -euo pipefail

strict=false
check_name='CI result'
dry_run=false
repo=
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

while [ $# -gt 0 ]; do
    case $1 in
        --strict) strict=true ;;
        --check-name) check_name=${2:?--check-name needs a value}; shift ;;
        --dry-run) dry_run=true ;;
        -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "unknown option: $1" >&2; exit 2 ;;
        *) repo=$1 ;;
    esac
    shift
done

if [ -z "$repo" ]; then
    repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
fi

body=$(jq --argjson strict "$strict" --arg check "$check_name" '
    (.rules[] | select(.type == "required_status_checks") | .parameters) |=
        (.strict_required_status_checks_policy = $strict
         | .required_status_checks = [{context: $check}])
' "$here/main-ruleset.json")
name=$(printf '%s' "$body" | jq -r .name)

if [ "$dry_run" = true ]; then
    echo "Would apply to $repo:" >&2
    printf '%s\n' "$body"
    exit 0
fi

# Only this repository's own rulesets (not ones inherited from an organisation,
# which a repo admin cannot update), across every page.
id=$(gh api --paginate "repos/$repo/rulesets?includes_parents=false&per_page=100" \
    --jq ".[] | select(.name == \"$name\") | .id" | head -n 1)
if [ -n "$id" ]; then
    echo "Updating ruleset '$name' ($id) on $repo"
    printf '%s' "$body" | gh api -X PUT "repos/$repo/rulesets/$id" --input - --jq '"ok: \(.name) \(.enforcement)"'
else
    echo "Creating ruleset '$name' on $repo"
    printf '%s' "$body" | gh api -X POST "repos/$repo/rulesets" --input - --jq '"ok: \(.name) \(.enforcement)"'
fi
