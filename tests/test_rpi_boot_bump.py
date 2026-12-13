"""Host-only checks of ci/update-rpi-boot-lock.py, which refreshes debian/rpi-boot.lock."""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "ci/update-rpi-boot-lock.py"

INDEX = """\
Package: linux-image-6.12.10+rpt-rpi-v8
Version: 1:6.12.10-1+rpt1
Filename: pool/main/l/linux/linux-image-6.12.10+rpt-rpi-v8_6.12.10-1+rpt1_arm64.deb
SHA256: {a}

Package: linux-image-6.18.70+rpt-rpi-v8
Version: 1:6.18.70-1+rpt2
Filename: pool/main/l/linux/linux-image-6.18.70+rpt-rpi-v8_6.18.70-1+rpt2_arm64.deb
SHA256: {b}

Package: linux-image-6.18.9+rpt-rpi-v8
Version: 1:6.18.9-1+rpt1
Filename: pool/main/l/linux/linux-image-6.18.9+rpt-rpi-v8_6.18.9-1+rpt1_arm64.deb
SHA256: {c}

Package: linux-image-6.18.80+rpt-rpi-2712
Version: 1:6.18.80-1+rpt1
Filename: pool/main/l/linux/linux-image-6.18.80+rpt-rpi-2712_6.18.80-1+rpt1_arm64.deb
SHA256: {c}

Package: raspi-firmware
Version: 1:1.20261201-1
Filename: pool/main/r/raspi-firmware/raspi-firmware_1.20261201-1_all.deb
SHA256: {d}
""".format(a="a" * 64, b="b" * 64, c="c" * 64, d="d" * 64)


@pytest.mark.skipif(shutil.which("dpkg") is None, reason="needs dpkg to order versions")
def test_picks_newest_v8_kernel_and_firmware_and_keeps_the_header(tmp_path):
    lock = tmp_path / "rpi-boot.lock"
    lock.write_text("# header\nbase_url=https://example.test/debian\nkernel.version=old\n")
    index = tmp_path / "Packages"
    index.write_text(INDEX)
    subprocess.run(["python3", "-I", str(SCRIPT), str(lock), "--index", str(index)], check=True)
    entries = dict(
        line.partition("=")[::2] for line in lock.read_text().splitlines() if "=" in line
    )
    assert lock.read_text().startswith("# header\n")
    assert entries["kernel.version"] == "1:6.18.70-1+rpt2"  # newer 2712 flavour (6.18.80) must be ignored
    assert entries["kernel.path"].endswith("linux-image-6.18.70%2Brpt-rpi-v8_6.18.70-1%2Brpt2_arm64.deb")
    assert entries["kernel.sha256"] == "b" * 64
    assert entries["firmware.version"] == "1:1.20261201-1"
    assert entries["firmware.sha256"] == "d" * 64
