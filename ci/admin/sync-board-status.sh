#!/bin/bash
# Reconcile the Status field of the EmonOS project board with live issue state.
#
# Needs the gh CLI signed in with the `project` scope (gh auth refresh -s project)
# and jq. Dry run by default; --apply writes the changes.
#
#   ci/admin/sync-board-status.sh [--apply] [--owner OWNER] [--number N] [OWNER/REPO ...]
#
# Rules (only the unambiguous ones, so it is safe to re-run):
#   closed issue on the board, Status not Done     -> Done
#   open issue on the board, Status Done           -> In Progress
# Everything else (Todo, In Progress, Blocked) is set by hand and left alone.
set -euo pipefail

apply=false
owner=jeremypoulter
number=3
repos=()
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) apply=true ;;
    --owner) owner=$2; shift ;;
    --number) number=$2; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) repos+=("$1") ;;
  esac
  shift
done
[ ${#repos[@]} -gt 0 ] || repos=("$owner/EmonOS" "$owner/emoncms-docker")

fields=$(gh project field-list "$number" --owner "$owner" --format json)
field_id=$(jq -r '.fields[] | select(.name=="Status").id' <<<"$fields")
opt() { jq -r --arg n "$1" '.fields[] | select(.name=="Status").options[] | select(.name==$n).id' <<<"$fields"; }
project_id=$(gh project view "$number" --owner "$owner" --format json --jq .id)
items=$(gh project item-list "$number" --owner "$owner" --limit 1000 --format json)
# Refuse to reconcile a truncated snapshot: missing items would look "not on the board".
jq -e '(.items | length) >= .totalCount' <<<"$items" >/dev/null ||
  { echo "board has more items than the 1000 fetched; refusing to continue" >&2; exit 1; }

for repo in "${repos[@]}"; do
  gh api "repos/$repo/issues?state=all&per_page=100" --paginate \
    --jq '.[] | select(.pull_request|not) | [.number,.state,.title] | @tsv' |
  while IFS=$'\t' read -r n state title; do
    row=$(jq -r --arg r "$repo" --argjson n "$n" \
      '.items[] | select((.content.repository|ascii_downcase)==($r|ascii_downcase) and .content.number==$n) | [.id,(.status // "")] | @tsv' <<<"$items")
    [ -n "$row" ] || continue   # not on the board
    IFS=$'\t' read -r item cur <<<"$row"
    want=
    if [ "$state" = closed ] && [ "$cur" != Done ]; then want=Done
    elif [ "$state" = open ] && [ "$cur" = Done ]; then want="In Progress"; fi
    [ -n "$want" ] || continue
    echo "$repo#$n: ${cur:-none} -> $want  $title"
    if $apply; then
      gh project item-edit --id "$item" --project-id "$project_id" \
        --field-id "$field_id" --single-select-option-id "$(opt "$want")" >/dev/null
    fi
  done
done
$apply || echo "(dry run; pass --apply to write)"
