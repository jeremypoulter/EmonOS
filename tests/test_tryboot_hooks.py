"""Host-only checks of the Pi tryboot slot hook and reboot wrapper."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
HOOK = ROOT / "common/ota/install-check"
REBOOT = ROOT / "debian/rootfs-overlay-rpi4/usr/bin/emonos-reboot"
CMDLINE = ("console=ttyS0,115200 root=PARTUUID=8d3d53e3-6d49-4c38-8349-aff6859e82fd "
           "rootfstype=squashfs ro rauc.slot=A systemd.condition-first-boot=true\n")
MACHINE_ID = "0123456789abcdef0123456789abcdef"


def post_install(tmp_path, slot, machine_id=None):
    (tmp_path / "cmdline.txt").write_text(CMDLINE)
    id_file = tmp_path / "machine-id"
    if machine_id:
        id_file.write_text(machine_id + "\n")
    env = {"PATH": os.environ["PATH"], "RAUC_SLOT_CLASS": "kernel", "RAUC_SLOT_BOOTNAME": slot,
           "EMONOS_SLOT_MOUNT": str(tmp_path), "EMONOS_MACHINE_ID_FILE": str(id_file)}
    result = subprocess.run([str(HOOK), "slot-post-install"], env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return (tmp_path / "cmdline.txt").read_text()


def test_post_install_names_slot_b_and_its_root(tmp_path):
    text = post_install(tmp_path, "B", MACHINE_ID)
    assert "rauc.slot=B" in text and "rauc.slot=A" not in text
    assert "root=PARTUUID=a3ec664e-32ce-4665-95ea-7ae90ce9aa20" in text
    assert f"systemd.machine_id={MACHINE_ID}" in text
    assert "condition-first-boot" not in text
    assert text.count("\n") == 1 and not (tmp_path / "cmdline.txt.new").exists()


def test_post_install_without_a_machine_id_keeps_first_boot(tmp_path):
    text = post_install(tmp_path, "A")
    assert "rauc.slot=A" in text and "systemd.condition-first-boot=true" in text
    assert "machine_id" not in text


def test_post_install_ignores_other_slot_classes(tmp_path):
    (tmp_path / "cmdline.txt").write_text(CMDLINE)
    env = {"PATH": os.environ["PATH"], "RAUC_SLOT_CLASS": "rootfs", "RAUC_SLOT_BOOTNAME": "B",
           "EMONOS_SLOT_MOUNT": str(tmp_path)}
    subprocess.run([str(HOOK), "slot-post-install"], env=env, check=True)
    assert (tmp_path / "cmdline.txt").read_text() == CMDLINE


def reboot(tmp_path, pending):
    fake = tmp_path / "fake-systemctl"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$EMONOS_CALL"\n')
    fake.chmod(0o755)
    if pending:
        (tmp_path / "emonos-pending").write_text("")
    env = {"PATH": os.environ["PATH"], "EMONOS_BOOT_CONTROL": str(tmp_path),
           "EMONOS_REBOOT_COMMAND": str(fake), "EMONOS_CALL": str(tmp_path / "call")}
    subprocess.run([str(REBOOT)], env=env, check=True)
    return (tmp_path / "call").read_text().strip()


def test_reboot_uses_tryboot_only_while_a_trial_is_pending(tmp_path):
    assert reboot(tmp_path, pending=False) == "reboot"
    assert reboot(tmp_path, pending=True) == "reboot --reboot-argument=0 tryboot"
