# Repository administration

`apply-repo-settings.sh` applies `main-ruleset.json` to a repository. It needs
the `gh` CLI signed in as an admin of that repository, and `jq`. Run it by hand
(or from your machine); CI does not hold admin rights.

```sh
ci/admin/apply-repo-settings.sh --dry-run          # show what would be sent
ci/admin/apply-repo-settings.sh                    # EmonOS: strict up-to-date off
ci/admin/apply-repo-settings.sh --strict OWNER/emoncms-docker   # fork: strict on
```

The ruleset protects the default branch:

- no deletion and no force pushes;
- changes arrive through a pull request, with all review threads resolved
  (zero approvals needed while the team is one person);
- the single required status check is `CI result`, the aggregator job in
  `.github/workflows/ci.yml` that passes only when every other job passed, so
  adding or renaming jobs never means editing the ruleset;
- repository admins can bypass through a pull request (never by pushing).

"Require branches to be up to date" is off for EmonOS and on for the
emoncms-docker fork. A merge queue waits until the repository moves to the OEM
organisation; `ci.yml` already has the `merge_group` trigger it will need.

## Board status sync

`sync-board-status.sh` reconciles the Status field of the
[project board](https://github.com/users/jeremypoulter/projects/3) with live
issue state. It needs `gh` with the `project` scope and `jq`, and is a dry run
unless given `--apply`. Closed issues not marked Done become Done, and open
issues marked Done go back to In Progress. Todo, In Progress and Blocked are
otherwise left to be set by hand.
