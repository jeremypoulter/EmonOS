"""Host-only OTA preparation checks, independent of Buildroot output."""

import os
import re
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
    post_image = (EXTERNAL.parent / "common/image/rpi-boot-images.sh").read_text()
    assert "rootwait=30" in post_image and "panic=10" in post_image
    assert "cgroup_enable=memory" in post_image
    pi_kernel = (external / "board/raspberrypi/rpi4/kernel-squashfs.config").read_text()
    assert "CONFIG_BOOTPARAM_SOFTLOCKUP_PANIC=y" in pi_kernel
    assert "CONFIG_BOOTPARAM_HUNG_TASK_PANIC=y" in pi_kernel
    assert "rootwait ro" not in post_image


def test_debian_pi_config_hands_watchdog_to_kernel():
    # A hung trial slot only falls back if the firmware enables the watchdog.
    config = (EXTERNAL.parent / "debian/rpi/config.txt").read_text().splitlines()
    assert "dtparam=watchdog=on" in config


def test_pi_uses_tryboot_not_uboot():
    external = EXTERNAL
    board = external / "board/raspberrypi/rpi4"
    for removed in ("boot.cmd", "uboot-squashfs.config", "extlinux.conf.in"):
        assert not (board / removed).exists()
    assert not (board / "rootfs-overlay/etc/fw_env.config").exists()
    assert "UBOOT" not in (external / "configs/emonos_rpi4_defconfig").read_text()
    config = (board / "config.txt").read_text().splitlines()
    assert "kernel=Image" in config and "dtparam=watchdog=on" in config
    assert not any("u-boot" in line for line in config)
    common = EXTERNAL.parent / "common"
    import subprocess
    render = common / "genimage/render-rpi4-disk.sh"
    layout = subprocess.run([str(render), "gpt"], check=True, capture_output=True, text=True).stdout
    # genimage rejects partition-type under gpt; a hybrid board needs it.
    assert "partition-type =" not in layout and "gpt" in layout
    hybrid = subprocess.run([str(render), "hybrid"], check=True, capture_output=True, text=True).stdout
    assert hybrid.count("partition-type = 0xC") == 3 and '"hybrid"' in hybrid
    # Partition numbers in autoboot.txt: 1 boot-control, 2 slot A, 3 slot B.
    order = [m.group(1) for m in re.finditer(r"partition (\S+) \{", layout)]
    assert order == ["boot", "kernel-a", "kernel-b", "system-a", "system-b", "data"]
    assert "bootstate" not in layout
    boot_images = (common / "image/rpi-boot-images.sh").read_text()
    assert "boot_partition=2" in boot_images and "tryboot_a_b=1" in boot_images
    # Both builds assemble the boot partitions with the one shared script.
    assert "image/rpi-boot-images.sh" in (board / "post-image.sh").read_text()
    assert "image/rpi-boot-images.sh" in (EXTERNAL.parent / "debian/build.sh").read_text()


@pytest.mark.parametrize("architecture,board,backend,compatible", [
    ("x86_64", "x86-64-vm", "grub", "emonos-x86-64-vm"),
    ("aarch64", "rpi4", "custom", "emonos-rpi4-tryboot-v1"),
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
    if variant == "debian":
        compatible = compatible.replace("emonos-", "emonos-debian-", 1)
    assert f"compatible={compatible}" in content
    assert f"bootloader={backend}" in content
    assert "@" not in content
    assert "readonly=true" in content
    assert "bundle-formats=verity" in content
    if backend == "custom":
        assert "bootloader-custom-backend=/usr/libexec/emonos-rauc-tryboot" in content
        assert (target / "usr/libexec/emonos-rauc-tryboot").stat().st_mode & 0o111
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
    ("emonos-rpi4-tryboot-v1", "emonos-rpi4-tryboot-v1", 0),
    ("emonos-rpi4-bootstate-v2", "emonos-rpi4-tryboot-v1", 10),
    ("emonos-rpi4-tryboot-v1", "emonos-rpi4-bootstate-v2", 10),
    ("emonos-rpi4", "emonos-rpi4-tryboot-v1", 10),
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


def test_enable_units_follows_the_shared_preset(tmp_path):
    # Buildroot has no host systemctl, so common/app/enable-units.sh applies the
    # preset the Debian build gives to `systemctl preset-all`.
    import shutil
    import subprocess
    common = EXTERNAL.parent / "common"
    shutil.copytree(common / "app/rootfs-overlay", tmp_path, dirs_exist_ok=True)
    shutil.copytree(common / "rpi/rootfs-overlay", tmp_path, dirs_exist_ok=True)
    subprocess.run([str(common / "app/enable-units.sh"), str(tmp_path)], check=True)
    wants = tmp_path / "etc/systemd/system"
    enabled = {
        f"{link.parent.name}/{link.name}"
        for link in wants.glob("*.wants/*") if link.is_symlink()
    }
    assert {
        "multi-user.target.wants/emonos-app.service",
        "multi-user.target.wants/emonos-tryboot.service",
        "local-fs.target.wants/emonos-first-boot.service",
        "local-fs.target.wants/mnt-data.mount",
        "multi-user.target.wants/etc-ssh.mount",
    } <= enabled
    # Every link resolves to a real unit file.
    assert all((link.parent / link.readlink()).is_file()
               for link in wants.glob("*.wants/*") if link.is_symlink())
