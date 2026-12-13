#!/usr/bin/env python3
"""Move the pinned snapshot.debian.org timestamp to a recent capture.

DEBIAN_SNAPSHOT is set in two places that must stay equal: the builder image
(ci/builder/debian.Dockerfile) and debian/build.sh. This picks the newest
capture that is at least MIN_AGE_HOURS old (so the capture is settled on the
mirrors) and rewrites both. Run by .github/workflows/debian-snapshot-bump.yml,
which opens a PR when the files change (#74). Renovate has no datasource for
this, and a snapshot timestamp has no "newer version" semantics of its own.

Usage: ci/update-debian-snapshot.py [--index FILE] [--now YYYYMMDDTHHMMSSZ]
"""

import argparse
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
TARGETS = [
    (ROOT / "ci/builder/debian.Dockerfile", re.compile(r"(ARG DEBIAN_SNAPSHOT=)(\d{8}T\d{6}Z)")),
    (ROOT / "debian/build.sh", re.compile(r"(snapshot=\$\{DEBIAN_SNAPSHOT:-)(\d{8}T\d{6}Z)")),
]
STAMP = re.compile(r'href="(\d{8}T\d{6}Z)/"')
MIN_AGE_HOURS = 48
FORMAT = "%Y%m%dT%H%M%SZ"


def parse_stamp(stamp):
    return datetime.strptime(stamp, FORMAT).replace(tzinfo=timezone.utc)


def pick(index_text, now):
    cutoff = now - timedelta(hours=MIN_AGE_HOURS)
    settled = [s for s in STAMP.findall(index_text) if parse_stamp(s) <= cutoff]
    if not settled:
        raise SystemExit("no snapshot capture old enough in the index")
    return max(settled)


def fetch_index(now):
    # The cutoff can fall in the previous month; look at both months.
    cutoff = now - timedelta(hours=MIN_AGE_HOURS)
    pages = []
    for moment in (cutoff, now):
        url = (
            "https://snapshot.debian.org/archive/debian/"
            f"?year={moment.year}&month={moment.month}"
        )
        with urllib.request.urlopen(url, timeout=60) as response:
            pages.append(response.read().decode())
    return "\n".join(pages)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", help="read this snapshot listing instead of downloading it")
    parser.add_argument("--now", help="override the current time (tests)")
    args = parser.parse_args()
    now = parse_stamp(args.now) if args.now else datetime.now(timezone.utc)
    index = Path(args.index).read_text() if args.index else fetch_index(now)
    stamp = pick(index, now)

    current = None
    for path, pattern in TARGETS:
        text = path.read_text()
        match = pattern.search(text)
        if not match:
            raise SystemExit(f"{path}: no DEBIAN_SNAPSHOT pin found")
        current = current or match.group(2)
        # Never move backwards.
        if match.group(2) >= stamp:
            print(f"{path.name}: already at {match.group(2)}")
            continue
        path.write_text(pattern.sub(lambda m: m.group(1) + stamp, text, count=1))
    print(f"snapshot {current} -> {max(current, stamp)}")


if __name__ == "__main__":
    main()
