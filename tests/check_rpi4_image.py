#!/usr/bin/env python3
"""Validate the Pi factory image's tryboot A/B layout and RAUC identity."""

import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).parents[1]
OUTPUT = ROOT / "output/rpi4"
COMPATIBLE = "emonos-rpi4-tryboot-v1"
EXPECTED = ["boot", "kernel-a", "kernel-b", "system-a", "system-b", "data"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def mcopy(image: Path, offset: int, source: str) -> bytes:
    """Read one file out of a FAT partition inside a disk image."""
    # The runner has no mtools; Buildroot builds it for genimage.
    host_mcopy = OUTPUT / "host/bin/mcopy"
    tool = str(host_mcopy) if host_mcopy.is_file() else "mcopy"
    return subprocess.check_output(
        [tool, "-n", "-i", f"{image}@@{offset}", f"::{source}", "-"],
    )


def main() -> None:
    image = OUTPUT / "images/emonos-rpi4.img"
    require(image.is_file(), f"missing Pi build artifact: {image}")
    table = json.loads(subprocess.check_output(
        ["sfdisk", "--json", str(image)], text=True,
    ))["partitiontable"]
    partitions = table["partitions"]
    require([p.get("name") for p in partitions] == EXPECTED,
            "Pi partition order does not match autoboot.txt's partition numbers")
    offsets = {p["name"]: p["start"] * table["sectorsize"] for p in partitions}

    autoboot = mcopy(image, offsets["boot"], "autoboot.txt").decode()
    require("tryboot_a_b=1" in autoboot and autoboot.count("boot_partition=2") == 2,
            "factory autoboot.txt does not commit slot A with no trial")
    mcopy(image, offsets["boot"], "emonos-bad-B")  # factory slot B is reported bad
    for slot, name, uuid in (
        ("A", "kernel-a", "8d3d53e3-6d49-4c38-8349-aff6859e82fd"),
        ("B", "kernel-b", "a3ec664e-32ce-4665-95ea-7ae90ce9aa20"),
    ):
        cmdline = mcopy(image, offsets[name], "cmdline.txt").decode()
        require(f"rauc.slot={slot}" in cmdline and f"root=PARTUUID={uuid}" in cmdline,
                f"slot {slot} cmdline.txt does not select its own root")
        require("panic=10" in cmdline, f"slot {slot} cmdline.txt lacks panic=10")
        require("cgroup_enable=memory" in cmdline,
                f"slot {slot} cmdline.txt lacks cgroup_enable=memory (Docker memory limits)")
        for needed in ("Image", "bcm2711-rpi-4-b.dtb", "config.txt", "start4.elf"):
            mcopy(image, offsets[name], needed)

    system = (OUTPUT / "target/etc/rauc/system.conf").read_text()
    require(f"compatible={COMPATIBLE}" in system,
            "factory RAUC compatibility identity is not tryboot-v1")
    require("bootloader=custom" in system, "RAUC is not using the tryboot backend")
    info = json.loads(subprocess.check_output([
        str(OUTPUT / "host/bin/rauc"),
        f"--keyring={OUTPUT / 'target/etc/rauc/keyring.pem'}",
        "info", "--output-format=json", str(OUTPUT / "images/emonos-rpi4.raucb"),
    ], text=True))
    require(info["compatible"] == COMPATIBLE,
            "Pi update bundle does not use the tryboot-v1 compatibility identity")

    print("Pi tryboot image layout and RAUC compatibility checks passed")


if __name__ == "__main__":
    main()
