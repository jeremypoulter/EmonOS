#!/usr/bin/env python3
"""Move a distro's pinned apt snapshot timestamp (and, for Ubuntu, its base image).

Both builds install packages from a dated snapshot so rebuilds are
reproducible. Renovate has no datasource for a snapshot timestamp, so the weekly
snapshot-bump workflow runs this script and opens a PR when files change (#74).

  debian  DEBIAN_SNAPSHOT, in ci/builder/debian.Dockerfile and debian/build.sh
          (must stay equal). Picks the newest snapshot.debian.org capture that
          is at least 48 h old, so it is settled on the mirrors.
  ubuntu  UBUNTU_SNAPSHOT and the base image digest in ci/builder/Dockerfile.
          snapshot.ubuntu.com has no capture index and serves any timestamp, so
          the stamp is simply now minus 1 h. The two must move together: a newer
          base image carries updates an older snapshot lacks, and apt then fails
          with held broken packages. Renovate's digest updates for the image are
          disabled for that reason. The snapshot is only moved when the digest
          changes, and the digest is read just before the stamp is chosen.

A pin never moves backwards, except that a new Ubuntu base digest always sets the
snapshot to the fresh stamp, so the pair is never published half-moved.

Usage: ci/update-snapshot.py DISTRO [--digest sha256:... | --fetch-digest]
           [--index FILE] [--now YYYYMMDDTHHMMSSZ] [--describe]
"""

import argparse
import re
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
STAMP = re.compile(r'href="(\d{8}T\d{6}Z)/"')
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
FORMAT = "%Y%m%dT%H%M%SZ"

DISTROS = {
    "debian": {
        "min_age_hours": 48,
        "targets": [
            (ROOT / "ci/builder/debian.Dockerfile", re.compile(r"(ARG DEBIAN_SNAPSHOT=)(\d{8}T\d{6}Z)")),
            (ROOT / "debian/build.sh", re.compile(r"(snapshot=\$\{DEBIAN_SNAPSHOT:-)(\d{8}T\d{6}Z)")),
        ],
        "branch": "deps/debian-snapshot-{stamp}",
        "title": "debian: move the snapshot pin to {stamp}",
        "body": "Automated move of `DEBIAN_SNAPSHOT` in the builder image and `debian/build.sh` to a settled "
                "snapshot.debian.org capture (#74). Merge only when the Debian builds and tests are green.",
    },
    "ubuntu": {
        "min_age_hours": 1,
        "targets": [
            (ROOT / "ci/builder/Dockerfile", re.compile(r"(ARG UBUNTU_SNAPSHOT=)(\d{8}T\d{6}Z)")),
        ],
        # The base image the snapshot has to match.
        "dockerfile": ROOT / "ci/builder/Dockerfile",
        "from": re.compile(r"(?m)^(FROM ubuntu:[^@\s]+@)(sha256:[a-f0-9]{64})"),
        # Keyed on the digest so a re-run for the same upstream digest finds its PR.
        "branch": "deps/ubuntu-builder-{digest12}",
        "title": "ci: move the builder base digest and apt snapshot to {stamp}",
        "body": "Automated move of the Ubuntu base image digest and `UBUNTU_SNAPSHOT` in ci/builder/Dockerfile, "
                "together. Merge only when the Buildroot builds and tests are green.",
    },
}


def parse_stamp(stamp):
    return datetime.strptime(stamp, FORMAT).replace(tzinfo=timezone.utc)


def cutoff(now, config):
    return now - timedelta(hours=config["min_age_hours"])


def pick(index_text, now, config=DISTROS["debian"]):
    """Newest capture in a snapshot.debian.org listing that is old enough."""
    limit = cutoff(now, config)
    settled = [s for s in STAMP.findall(index_text) if parse_stamp(s) <= limit]
    if not settled:
        raise SystemExit("no snapshot capture old enough in the index")
    return max(settled)


def fetch_debian_index(now, config):
    # The cutoff can fall in the previous month; look at both months.
    pages = []
    for moment in (cutoff(now, config), now):
        url = f"https://snapshot.debian.org/archive/debian/?year={moment.year}&month={moment.month}"
        with urllib.request.urlopen(url, timeout=60) as response:
            pages.append(response.read().decode())
    return "\n".join(pages)


def fetch_digest(dockerfile):
    text = dockerfile.read_text()
    tag = re.search(r"(?m)^FROM (ubuntu:[^@\s]+)@", text)
    if not tag:
        raise SystemExit(f"{dockerfile}: no FROM ubuntu pin found")
    out = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", tag.group(1), "--format", "{{.Manifest.Digest}}"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return out


def move_pins(config, stamp, digest=None):
    """Rewrite the pins. Returns True when a file changed."""
    changed = False
    digest_changed = False
    if digest is not None:
        if not DIGEST.fullmatch(digest):
            raise SystemExit(f"not a sha256 digest: {digest}")
        path, pattern = config["dockerfile"], config["from"]
        match = pattern.search(path.read_text())
        if not match:
            raise SystemExit(f"{path}: no base image digest pin found")
        if match.group(2) == digest:
            # Same base image: leave the snapshot alone, so no PR is opened.
            return False
        path.write_text(pattern.sub(lambda m: m.group(1) + digest, path.read_text(), count=1))
        changed = digest_changed = True
    for path, pattern in config["targets"]:
        text = path.read_text()
        match = pattern.search(text)
        if not match:
            raise SystemExit(f"{path}: no snapshot pin found")
        if match.group(2) >= stamp and not digest_changed:  # never move backwards
            print(f"{path.name}: already at {match.group(2)}")
            continue
        path.write_text(pattern.sub(lambda m: m.group(1) + stamp, text, count=1))
        changed = True
    return changed


def describe(config):
    """The branch, title and PR body for the current file contents, as KEY=VALUE lines."""
    stamp = config["targets"][0][1].search(config["targets"][0][0].read_text()).group(2)
    digest12 = ""
    if "from" in config:
        digest12 = config["from"].search(config["dockerfile"].read_text()).group(2)[len("sha256:"):][:12]
    values = {"stamp": stamp, "digest12": digest12}
    return {
        "branch": config["branch"].format(**values),
        "title": config["title"].format(**values),
        "body": config["body"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("distro", choices=sorted(DISTROS))
    parser.add_argument("--digest", help="ubuntu: the base image's current digest")
    parser.add_argument("--fetch-digest", action="store_true", help="ubuntu: read the digest with docker buildx")
    parser.add_argument("--index", help="debian: read this snapshot listing instead of downloading it")
    parser.add_argument("--now", help="override the current time (tests)")
    parser.add_argument("--describe", action="store_true", help="print branch/title/body for the PR and exit")
    args = parser.parse_args()
    config = DISTROS[args.distro]
    if args.describe:
        for key, value in describe(config).items():
            print(f"{key}={value}")
        return
    now = parse_stamp(args.now) if args.now else datetime.now(timezone.utc)
    digest = None
    if "from" in config:
        digest = args.digest or (fetch_digest(config["dockerfile"]) if args.fetch_digest else None)
        if digest is None:
            raise SystemExit("ubuntu needs --digest or --fetch-digest")
        stamp = cutoff(now, config).strftime(FORMAT)
    else:
        index = Path(args.index).read_text() if args.index else fetch_debian_index(now, config)
        stamp = pick(index, now, config)
    print("pins moved" if move_pins(config, stamp, digest) else "pins already current")


if __name__ == "__main__":
    main()
