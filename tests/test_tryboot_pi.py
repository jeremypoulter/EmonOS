"""Host-only checks of the Buildroot Pi tryboot glue (cmdline stamping, reboot arming)."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
CMDLINE = ROOT / "common/app/rootfs-overlay/usr/libexec/emonos-cmdline"
TRYBOOT = ROOT / "buildroot-external/board/raspberrypi/rpi4/rootfs-overlay/usr/libexec/emonos-tryboot"
BACKEND = ROOT / "common/ota/rauc-tryboot-backend"
FACTORY = "[all]\ntryboot_a_b=1\nboot_partition=2\n[tryboot]\nboot_partition=2\n"
BASE = "console=ttyS0 ro panic=10 systemd.condition-first-boot=true"
MACHINE_ID = "0123456789abcdef0123456789abcdef"


def stamp(path, *args):
    return subprocess.run([str(CMDLINE), str(path), *args], capture_output=True, text=True)


def test_cmdline_sets_slot_and_machine_id(tmp_path):
    f = tmp_path / "cmdline.txt"
    f.write_text(BASE + "\n")
    assert stamp(f, "--slot", "B", "--machine-id", MACHINE_ID).returncode == 0
    words = f.read_text().split()
    assert "rauc.slot=B" in words
    assert "root=PARTUUID=a3ec664e-32ce-4665-95ea-7ae90ce9aa20" in words
    assert f"systemd.machine_id={MACHINE_ID}" in words
    assert not any(w.startswith("systemd.condition-first-boot") for w in words)
    assert "panic=10" in words and "ro" in words
    # Restamping for the other slot replaces, never duplicates.
    assert stamp(f, "--slot", "A").returncode == 0
    words = f.read_text().split()
    assert [w for w in words if w.startswith(("rauc.slot=", "root="))] == [
        "root=PARTUUID=8d3d53e3-6d49-4c38-8349-aff6859e82fd", "rauc.slot=A"]
    assert f"systemd.machine_id={MACHINE_ID}" in words
    assert not (tmp_path / "cmdline.txt.new").exists()


def test_cmdline_rejects_bad_input(tmp_path):
    f = tmp_path / "cmdline.txt"
    f.write_text(BASE + "\n")
    assert stamp(f, "--slot", "C").returncode != 0
    assert stamp(f, "--machine-id", "nope").returncode != 0
    assert f.read_text() == BASE + "\n"


def env_for(ctl, booted):
    cmdline = ctl / "cmdline"
    cmdline.write_text(f"ro rauc.slot={booted}\n")
    return {"PATH": "/usr/bin:/bin", "EMONOS_BOOT_CONTROL": str(ctl), "EMONOS_CMDLINE": str(cmdline),
            "EMONOS_RAUC_BACKEND": str(BACKEND), "EMONOS_REBOOT_PARAM": str(ctl / "reboot-param"),
            "EMONOS_JOBS_COMMAND": f"cat {ctl / 'jobs'}"}


def tryboot(ctl, action, booted, jobs="1 reboot.target start running\n"):
    (ctl / "jobs").write_text(jobs)
    return subprocess.run([str(TRYBOOT), action], env=env_for(ctl, booted), capture_output=True, text=True)


def backend(ctl, booted, *args):
    result = subprocess.run([str(BACKEND), *args], env=env_for(ctl, booted), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_no_trial_means_plain_reboot(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    assert tryboot(tmp_path, "arm", "A").returncode == 0
    assert not (tmp_path / "reboot-param").exists()


def test_installed_update_reboots_into_trial_once(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    backend(tmp_path, "A", "set-primary", "B")
    assert tryboot(tmp_path, "arm", "A").returncode == 0
    assert (tmp_path / "reboot-param").read_text() == "0 tryboot\n"
    # In the trial slot: settle keeps it, and a reboot from it is never armed.
    (tmp_path / "reboot-param").unlink()
    assert tryboot(tmp_path, "settle", "B").returncode == 0
    assert (tmp_path / "emonos-pending").exists()
    assert tryboot(tmp_path, "arm", "B").returncode == 0
    assert not (tmp_path / "reboot-param").exists()


def test_fallback_withdraws_the_failed_trial(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    backend(tmp_path, "A", "set-primary", "B")
    tryboot(tmp_path, "arm", "A")
    # Watchdog or power cut: the committed slot A boots again.
    assert tryboot(tmp_path, "settle", "A").returncode == 0
    assert not (tmp_path / "emonos-pending").exists()
    assert not (tmp_path / "emonos-armed").exists()
    assert (tmp_path / "autoboot.txt").read_text() == FACTORY
    (tmp_path / "reboot-param").unlink()
    assert tryboot(tmp_path, "arm", "A").returncode == 0
    assert not (tmp_path / "reboot-param").exists()


def test_plain_reboot_before_arming_keeps_the_pending_install(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    backend(tmp_path, "A", "set-primary", "B")
    assert tryboot(tmp_path, "settle", "A").returncode == 0
    assert (tmp_path / "emonos-pending").exists()


def test_poweroff_keeps_the_pending_install_unarmed(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    backend(tmp_path, "A", "set-primary", "B")
    assert tryboot(tmp_path, "arm", "A", jobs="1 poweroff.target start running\n").returncode == 0
    assert not (tmp_path / "reboot-param").exists()
    assert not (tmp_path / "emonos-armed").exists()
    # A later power-on boots A; settle must keep the pending install.
    assert tryboot(tmp_path, "settle", "A").returncode == 0
    assert (tmp_path / "emonos-pending").exists()


def test_armed_marker_never_outlives_its_install(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    backend(tmp_path, "A", "set-primary", "B")
    tryboot(tmp_path, "arm", "A")
    assert (tmp_path / "emonos-armed").exists()
    backend(tmp_path, "B", "set-state", "B", "good")  # B booted and committed
    assert not (tmp_path / "emonos-armed").exists()
    # A new install of A from B starts with no stale armed marker.
    backend(tmp_path, "B", "set-primary", "A")
    assert (tmp_path / "emonos-pending").exists()
    assert not (tmp_path / "emonos-armed").exists()
