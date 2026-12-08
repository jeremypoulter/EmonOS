"""Host-only OTA preparation checks, independent of Buildroot output."""

import os
import subprocess
from pathlib import Path

import pytest


OTA = Path(__file__).parents[1] / "common/ota"
EXTERNAL = Path(__file__).parents[1] / "buildroot-external"


def test_grub_embeds_slot_selection_commands():
    config = (EXTERNAL / "configs/emonos_x86_64_vm_defconfig").read_text()
    line = next(line for line in config.splitlines()
                if line.startswith("BR2_TARGET_GRUB2_BUILTIN_MODULES_EFI="))
    modules = line.split('"')[1].split()
    assert {"test", "echo", "serial", "terminfo", "loadenv", "linux", "squash4"} <= set(modules)
    grub = (EXTERNAL / "board/pc/x86-64-vm/grub.cfg.in").read_text()
    assert "terminal_output serial" in grub
    assert 'echo "Booting Slot B"' in grub


def test_early_kernel_failure_reboots_and_root_wait_is_bounded():
    external = EXTERNAL
    kernel_policy = (external / "board/common/kernel-rauc.config").read_text()
    assert "CONFIG_PANIC_TIMEOUT=10" in kernel_policy
    assert "rootwait=30" in (external / "board/pc/x86-64-vm/grub.cfg.in").read_text()
    pi_boot = (external / "board/raspberrypi/rpi4/boot.cmd").read_text()
    assert pi_boot.count("rootwait=30") == 4
    assert "rootwait ro" not in pi_boot


def test_pi_bootstate_is_redundant_and_uses_fixed_partition_offsets():
    external = EXTERNAL
    uboot = (external / "board/raspberrypi/rpi4/uboot-squashfs.config").read_text()
    assert "CONFIG_ENV_IS_IN_MMC=y" in uboot
    assert "CONFIG_ENV_REDUNDANT=y" in uboot
    assert "CONFIG_ENV_APPEND=y" in uboot
    assert "CONFIG_ENV_MMC_DEVICE_INDEX=0" in uboot
    assert "CONFIG_ENV_OFFSET=0x48004400" in uboot
    assert "CONFIG_ENV_OFFSET_REDUND=0x48008400" in uboot
    assert "CONFIG_ENV_SIZE=0x4000" in uboot
    assert "CONFIG_CMD_SAVEENV=y" in uboot

    fw_env = (external / "board/raspberrypi/rpi4/rootfs-overlay/etc/fw_env.config")
    assert fw_env.read_text().splitlines() == [
        "/dev/disk/by-partlabel/bootstate 0x0000 0x4000 0x200",
        "/dev/disk/by-partlabel/bootstate 0x4000 0x4000 0x200",
    ]
    boot = (external / "board/raspberrypi/rpi4/boot.cmd").read_text()
    assert boot.count("if env save; then") == 2
    assert "mmc read" not in boot and "mmc write" not in boot


@pytest.mark.parametrize("architecture,board,backend,compatible", [
    ("x86_64", "x86-64-vm", "grub", "emonos-x86-64-vm"),
    ("aarch64", "rpi4", "uboot", "emonos-rpi4-bootstate-v2"),
])
@pytest.mark.parametrize("variant", ["buildroot", "debian"])
def test_target_config_and_public_only_keyring(tmp_path, architecture, board, backend, compatible, variant):
    target = tmp_path / "target"
    (target / "etc").mkdir(parents=True)
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "dev-cert.pem").write_text("PUBLIC CERTIFICATE")
    (keys / "dev-key.pem").write_text("PRIVATE KEY")
    config = tmp_path / "config"
    config.write_text(f"BR2_{architecture}=y\n")
    environment = {
        **os.environ, "EMONOS_RAUC_KEY_DIR": str(keys),
        "EMONOS_VERSION": "0.2.0-test", "BR2_CONFIG": str(config),
        "EMONOS_VARIANT": variant,
    }
    subprocess.run([str(OTA / "prepare-target.sh"), str(target)], env=environment, check=True)
    content = (target / "etc/rauc/system.conf").read_text()
    if variant == "debian" and board == "rpi4":
        # The Debian Pi boots with the firmware's tryboot, not U-Boot.
        compatible, backend = "emonos-rpi4-tryboot-v1", "custom"
        assert "bootloader-custom-backend=/usr/libexec/rauc-tryboot-backend" in content
    else:
        assert "bootloader-custom-backend" not in content
    if variant == "debian":
        compatible = compatible.replace("emonos-", "emonos-debian-", 1)
    assert f"compatible={compatible}" in content
    assert f"bootloader={backend}" in content
    assert "@" not in content
    assert "readonly=true" in content
    assert "bundle-formats=verity" in content
    if backend == "uboot":
        assert "boot-attempts=1\nboot-attempts-primary=1" in content
    assert (target / "etc/rauc/keyring.pem").read_text() == "PUBLIC CERTIFICATE"
    assert not list(target.rglob("dev-key.pem"))
    assert 'VERSION_ID="0.2.0-test"' in (target / "etc/os-release").read_text()


def test_dev_keys_refuse_incomplete_credentials(tmp_path):
    key = tmp_path / "dev-key.pem"
    key.write_text("do not overwrite")
    result = subprocess.run([str(OTA / "dev-keys.sh"), str(tmp_path)], capture_output=True)
    assert result.returncode != 0
    assert key.read_text() == "do not overwrite"
    assert not (tmp_path / "dev-cert.pem").exists()


def test_slot_local_fault_does_not_survive_next_normal_build(tmp_path):
    target = tmp_path / "target"
    (target / "etc").mkdir(parents=True)
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "dev-cert.pem").write_text("public certificate")
    (keys / "dev-key.pem").write_text("private key")
    config = tmp_path / "config"
    config.write_text("BR2_x86_64=y\n")
    environment = {**os.environ, "BR2_CONFIG": str(config),
                   "EMONOS_RAUC_KEY_DIR": str(keys), "EMONOS_VERSION": "0.2.0-broken",
                   "EMONOS_APP_FAULT": "fail-start"}
    subprocess.run([str(OTA / "prepare-target.sh"), str(target)], env=environment, check=True)
    fault = target / "etc/systemd/system/emonos-app.service.d/wp7-fault.conf"
    assert "ExecStart=/bin/false" in fault.read_text()
    assert not (target / "mnt/data").exists()
    environment.update(EMONOS_APP_FAULT="none", EMONOS_VERSION="0.1.0")
    subprocess.run([str(OTA / "prepare-target.sh"), str(target)], env=environment, check=True)
    assert not fault.parent.exists()


@pytest.mark.parametrize("system,bundle,expected", [
    ("emonos-rpi4-bootstate-v2", "emonos-rpi4-bootstate-v2", 0),
    ("emonos-rpi4", "emonos-rpi4-bootstate-v2", 10),
    ("emonos-rpi4", "emonos-x86-64-vm", 10),
    ("", "", 10),
])
def test_install_check_rejects_mismatch(system, bundle, expected):
    result = subprocess.run(
        [str(OTA / "install-check"), "install-check"], capture_output=True,
        env={**os.environ, "RAUC_SYSTEM_COMPATIBLE": system, "RAUC_MF_COMPATIBLE": bundle},
    )
    assert result.returncode == expected


@pytest.mark.parametrize("tracker,state,expected", [
    (True, "pending", 11), (True, "", 11), (True, None, 11), (True, "committed", 0),
    (False, None, 0), (False, "pending", 0),
])
def test_install_check_blocks_uncommitted_trial(tmp_path, tracker, state, expected):
    # The hook reads /run/emonos-slot-state; run a copy pointed at temp files.
    marker = tmp_path / "slot-tracker"
    if tracker:
        marker.write_text("x")
    script = tmp_path / "install-check"
    script.write_text((OTA / "install-check").read_text()
                      .replace("/run/emonos-slot-state", str(tmp_path / "state"))
                      .replace("/usr/lib/emonos/slot-tracker", str(marker)))
    script.chmod(0o755)
    if state is not None:
        (tmp_path / "state").write_text(state + "\n" if state else "")
    result = subprocess.run(
        [str(script), "install-check"], capture_output=True, text=True,
        env={**os.environ, "RAUC_SYSTEM_COMPATIBLE": "x", "RAUC_MF_COMPATIBLE": "x"},
    )
    assert result.returncode == expected
    if expected:
        assert "pending commit" in result.stderr
