"""Host-only checks of debian/rpi-boot.lock, the pinned Raspberry Pi OS packages."""

import re
from pathlib import Path
from urllib.parse import unquote

LOCK = Path(__file__).parents[1] / "debian/rpi-boot.lock"


def lock():
    entries = {}
    for line in LOCK.read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            entries[key] = value
    return entries


def test_every_package_is_pinned_by_sha256():
    entries = lock()
    assert entries["base_url"].startswith("https://")
    for package in ("kernel", "firmware"):
        assert re.fullmatch(r"[0-9a-f]{64}", entries[f"{package}.sha256"])
        assert entries[f"{package}.version"]
        assert entries[f"{package}.path"].endswith(".deb")


def test_paths_match_the_pinned_versions():
    entries = lock()
    for package in ("kernel", "firmware"):
        # Debian file names drop the epoch: 1:6.18.65-1+rpt1 -> 6.18.65-1+rpt1.
        version = entries[f"{package}.version"].split(":", 1)[-1]
        assert version in unquote(entries[f"{package}.path"])


def test_kernel_is_the_arm64_pi_flavour():
    # The Pi 4 runs the v8 (64-bit) kernel image, copied to kernel8.img.
    path = unquote(lock()["kernel.path"])
    assert "linux-image-" in path and "-rpi-v8_" in path and path.endswith("_arm64.deb")
