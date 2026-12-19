#!/usr/bin/env python3
"""Move the Buildroot builder's Ubuntu base digest and apt snapshot together.

ci/builder/Dockerfile pins the base image by digest and apt to a dated
snapshot.ubuntu.com timestamp (UBUNTU_SNAPSHOT). They must move together: a
newer base image carries security updates that an older snapshot does not have,
and apt then fails with held broken packages. Renovate would bump the digest
alone, so its digest updates for this image are disabled and this script (run
by .github/workflows/ubuntu-builder-bump.yml) moves both.

The snapshot is set to SNAPSHOT_LAG_HOURS before now, which is later than the
digest's publication as long as the digest was read just before running this.
snapshot.ubuntu.com resolves any timestamp to the nearest earlier capture.

Usage: ci/update-ubuntu-builder.py --digest sha256:... [--now YYYYMMDDTHHMMSSZ]
"""

import argparse
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

DOCKERFILE = Path(__file__).parents[1] / "ci/builder/Dockerfile"
FROM = re.compile(r"(?m)^(FROM ubuntu:[^@\s]+@)(sha256:[a-f0-9]{64})")
SNAPSHOT = re.compile(r"(ARG UBUNTU_SNAPSHOT=)(\d{8}T\d{6}Z)")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
FORMAT = "%Y%m%dT%H%M%SZ"
SNAPSHOT_LAG_HOURS = 1


def snapshot_for(now):
    return (now - timedelta(hours=SNAPSHOT_LAG_HOURS)).strftime(FORMAT)


def rewrite(text, digest, stamp):
    if not DIGEST.fullmatch(digest):
        raise SystemExit(f"not a sha256 digest: {digest}")
    for name, pattern in (("FROM digest", FROM), ("UBUNTU_SNAPSHOT", SNAPSHOT)):
        if not pattern.search(text):
            raise SystemExit(f"{DOCKERFILE}: no {name} pin found")
    old = FROM.search(text).group(2)
    if old == digest:
        # Same base image: keep the snapshot, so the weekly run opens no PR.
        return text
    # Never move the snapshot backwards.
    stamp = max(stamp, SNAPSHOT.search(text).group(2))
    text = FROM.sub(lambda m: m.group(1) + digest, text, count=1)
    return SNAPSHOT.sub(lambda m: m.group(1) + stamp, text, count=1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--digest", required=True, help="current digest of the pinned ubuntu tag")
    parser.add_argument("--now", help="override the current time (tests)")
    args = parser.parse_args()
    now = datetime.strptime(args.now, FORMAT).replace(tzinfo=timezone.utc) if args.now \
        else datetime.now(timezone.utc)
    text = DOCKERFILE.read_text()
    new = rewrite(text, args.digest, snapshot_for(now))
    if new == text:
        print("base digest already current")
    else:
        DOCKERFILE.write_text(new)
        print("moved base digest and UBUNTU_SNAPSHOT")


if __name__ == "__main__":
    main()
