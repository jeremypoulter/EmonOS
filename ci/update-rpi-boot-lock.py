#!/usr/bin/env python3
"""Refresh debian/rpi-boot.lock from the Raspberry Pi OS archive index.

Picks the newest linux-image-*+rpt-rpi-v8 and raspi-firmware packages and
rewrites their version, path and sha256 (the lock's comment header is kept).
Run by .github/workflows/rpi-boot-bump.yml, which opens a PR when the file
changes (#74). Renovate cannot do this: each bump needs a recomputed sha256.

Usage: ci/update-rpi-boot-lock.py [lock-file] [--index PATH-to-Packages-file]
"""

import argparse
import gzip
import re
import subprocess
import sys
import urllib.request
from functools import cmp_to_key
from pathlib import Path
from urllib.parse import quote

KERNEL_NAME = re.compile(r"^linux-image-\d+\.\d+\.\d+\+rpt-rpi-v8$")


def parse_packages(text):
    for stanza in text.split("\n\n"):
        fields = {}
        for line in stanza.splitlines():
            if ":" in line and not line.startswith((" ", "\t")):
                key, _, value = line.partition(":")
                fields[key] = value.strip()
        if "Package" in fields:
            yield fields


def dpkg_compare(a, b):
    for op, result in (("lt", -1), ("gt", 1)):
        if subprocess.run(["dpkg", "--compare-versions", a, op, b]).returncode == 0:
            return result
    return 0


def newest(packages, wanted):
    candidates = [p for p in packages if wanted(p["Package"])]
    if not candidates:
        raise SystemExit("no matching package in the archive index")
    return max(candidates, key=cmp_to_key(lambda x, y: dpkg_compare(x["Version"], y["Version"])))


def render(lock_text, base_url, kernel, firmware):
    header = [line for line in lock_text.splitlines() if line.startswith("#")]
    entries = {
        "base_url": base_url,
        "kernel.version": kernel["Version"],
        "kernel.path": quote(kernel["Filename"], safe="/_.-~"),
        "kernel.sha256": kernel["SHA256"],
        "firmware.version": firmware["Version"],
        "firmware.path": quote(firmware["Filename"], safe="/_.-~"),
        "firmware.sha256": firmware["SHA256"],
    }
    return "\n".join(header + [f"{k}={v}" for k, v in entries.items()]) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("lock", nargs="?", default="debian/rpi-boot.lock")
    parser.add_argument("--index", help="read this Packages file instead of downloading it")
    args = parser.parse_args()

    lock_path = Path(args.lock)
    lock_text = lock_path.read_text()
    base_url = next(
        line.partition("=")[2] for line in lock_text.splitlines() if line.startswith("base_url=")
    )
    if args.index:
        text = Path(args.index).read_text()
    else:
        url = f"{base_url}/dists/trixie/main/binary-arm64/Packages.gz"
        with urllib.request.urlopen(url, timeout=60) as response:
            text = gzip.decompress(response.read()).decode()

    packages = list(parse_packages(text))
    kernel = newest(packages, KERNEL_NAME.match)
    firmware = newest(packages, lambda name: name == "raspi-firmware")
    lock_path.write_text(render(lock_text, base_url, kernel, firmware))
    print(f"kernel {kernel['Version']}, firmware {firmware['Version']}", file=sys.stderr)


if __name__ == "__main__":
    main()
