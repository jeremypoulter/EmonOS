"""Boot and common runtime coverage for HW-3 and TEST-7."""

import base64
import json
import os
import subprocess
import zlib
from pathlib import Path

import pytest

from common import (
    DEBIAN, TARGET_COMPATIBLE, app_check_command, console_log_text, data_partition_device,
    disk_partition_count, save_report_file, summarize_console, wait_for_app,
)


REQUIRED_CGROUP_CONTROLLERS = {"cpu", "cpuset", "io", "memory", "pids"}

def _load_preload_images() -> dict[str, tuple[str, str]]:
    """Image refs come only from app/images.lock: {name: (source, local_tag)}."""
    lock = Path(__file__).parents[1] / "common/app/images.lock"
    values: dict[str, str] = {}
    for line in lock.read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key] = value
    names = sorted(key.removesuffix(".source") for key in values if key.endswith(".source"))
    return {name: (values[f"{name}.source"], values[f"{name}.local_tag"]) for name in names}


PRELOAD_IMAGES = _load_preload_images()


def test_target_image_is_present(target_name: str, repo_root: Path) -> None:
    """T1, HW-3: the selected target build produces its documented disk image."""
    images = {
        "x86-64-vm": "output/x86-64-vm/images/emonos-x86-64-vm.img",
        "rpi4": "output/rpi4/images/emonos-rpi4.img",
    }
    image = repo_root / images[target_name]
    assert image.is_file(), f"build {target_name} first; missing {image}"


def test_data_partition_type_matches_repart(target_name: str, repo_root: Path) -> None:
    """WP4: systemd-repart must match only the last data partition."""
    expected = "93c548ef-01e5-4bad-a92c-f5b0fd394e78"
    config = (repo_root / "common/app/rootfs-overlay/usr/lib/repart.d/80-emonos-data.conf")
    assert f"Type={expected}" in config.read_text()
    image = repo_root / f"output/{target_name}/images/emonos-{target_name}.img"
    if not image.is_file():
        pytest.skip(f"build {target_name} first")
    table = subprocess.check_output(["sfdisk", "-d", str(image)], text=True)
    partitions = [line for line in table.splitlines() if ".img" in line and " : " in line]
    # The data partition is the last one (7 on most images, 6 on the Debian Pi).
    assert f"type={expected}" in partitions[-1].lower()
    for line in partitions[:-1]:
        assert f"type={expected}" not in line.lower()


def test_pi_factory_data_image_is_compact(repo_root: Path) -> None:
    """WP8: shrink the populated Pi data FS; first boot grows it before preload."""
    images = repo_root / "output/rpi4/images"
    data_image = images / "data.ext4"
    disk_image = images / "emonos-rpi4.img"
    if not data_image.is_file() or not disk_image.is_file():
        pytest.skip("build the Pi image to check its compact data partition")
    assert data_image.stat().st_size < 3 * 1024**3
    assert data_image.stat().st_size > 1_200_000_000
    assert disk_image.stat().st_size < 4 * 1024**3
    table = subprocess.check_output(["sfdisk", "-d", str(disk_image)], text=True)
    data = [line for line in table.splitlines() if ".img" in line and " : " in line][-1]
    partition_bytes = int(data.split("size=")[1].split(",")[0].strip()) * 512
    assert partition_bytes >= data_image.stat().st_size


def test_pi_bootstate_environment_offset(target_name: str, repo_root: Path) -> None:
    """D8: Linux fw_setenv and U-Boot share both redundant 16 KiB copies."""
    if target_name != "rpi4" or DEBIAN:
        pytest.skip("only the Buildroot Pi uses the raw U-Boot environment")
    config = repo_root / "buildroot-external/board/raspberrypi/rpi4/rootfs-overlay/etc/fw_env.config"
    assert config.read_text().splitlines() == [
        "/dev/disk/by-partlabel/bootstate 0x0000 0x4000 0x200",
        "/dev/disk/by-partlabel/bootstate 0x4000 0x4000 0x200",
    ]
    image = repo_root / "output/rpi4/images/bootstate.img"
    if not image.is_file():
        pytest.skip("build the Pi image first")
    with image.open("rb") as bootstate:
        copies = [bootstate.read(0x4000), bootstate.read(0x4000)]
    assert copies[0] == copies[1]
    for environment in copies:
        expected_crc = int.from_bytes(environment[:4], "little")
        assert zlib.crc32(environment[5:]) == expected_crc
        assert environment[4] == 1
        assert b"BOOT_ORDER=A B" in environment

    disk_image = repo_root / "output/rpi4/images/emonos-rpi4.img"
    table = json.loads(subprocess.check_output(
        ["sfdisk", "--json", str(disk_image)], text=True,
    ))["partitiontable"]
    bootstate_partition = next(
        entry for entry in table["partitions"] if entry.get("name") == "bootstate"
    )
    absolute_offset = bootstate_partition["start"] * table["sectorsize"]
    uboot_config = (repo_root / "buildroot-external/board/raspberrypi/rpi4/uboot-squashfs.config").read_text()
    assert f"CONFIG_ENV_OFFSET=0x{absolute_offset:08x}" in uboot_config
    assert f"CONFIG_ENV_OFFSET_REDUND=0x{absolute_offset + 0x4000:08x}" in uboot_config


def test_targets_use_common_runtime(repo_root: Path) -> None:
    """T1, HW-3: both targets select the common EmonOS runtime and kernel policy."""
    for target in ("emonos_x86_64_vm", "emonos_rpi4"):
        content = (repo_root / f"buildroot-external/configs/{target}_defconfig").read_text()
        assert "BR2_EMONOS_RUNTIME=y" in content
        assert "board/common/kernel-container.config" in content


@pytest.mark.timeout(360)
def test_boot_runtime(command, expected_architecture: str) -> None:
    """T2, ARCH-4: boot architecture and common runtime over target serial."""
    assert command.run_check("uname -s") == ["Linux"]
    assert command.run_check("uname -m") == [expected_architecture]
    assert command.run_check("hostname") == ["emonos"]
    failed = command.run_check("systemctl --failed --no-pager --no-legend --plain || true")
    if failed:
        logs = command.run_check(
            "journalctl --no-pager -u emonos-app.service -u sshd.service -n 50 || true"
        )
        boot_logs = command.run_check("journalctl --no-pager -u mnt-boot.mount -n 30 || true")
        db_logs = command.run_check("docker logs emonos-db-1 2>&1 | head -85 || true")
        disk = command.run_check("df -h /mnt/data /var/lib/docker || true")
        pytest.fail("failed units: " + "\n".join([*failed, *logs, *boot_logs, *db_logs, *disk]))

    controllers = set(command.run_check("cat /sys/fs/cgroup/cgroup.controllers")[0].split())
    assert REQUIRED_CGROUP_CONTROLLERS <= controllers

    assert command.poll_until_success(
        "docker info >/dev/null 2>&1", tries=60, timeout=90.0, sleepduration=1
    )
    command.run_check("docker version >/dev/null")
    command.run_check("docker compose version")
    output = command.run_check("docker run --rm hello-world", timeout=120)
    assert "Hello from Docker!" in output


def test_vm_clock_comes_from_kvm(command, target_name: str) -> None:
    """Issue #103: the x86 VM keeps time with kvm-clock, not trapping emulated timers."""
    if target_name != "x86-64-vm":
        pytest.skip("only the x86 VM runs under a hypervisor")
    hypervisor = command.run_check("systemd-detect-virt --vm || true")
    if hypervisor != ["kvm"]:
        pytest.skip(f"kvm-clock needs KVM acceleration, not {hypervisor}")
    clocksource = "/sys/devices/system/clocksource/clocksource0"
    available = command.run_check(f"cat {clocksource}/available_clocksource")[0].split()
    current = command.run_check(f"cat {clocksource}/current_clocksource")[0]
    kernel = command.run_check(
        "journalctl -k -b --no-pager -o cat | grep -iE 'tsc|clocksource|kvm-clock|hpet' || true"
    )
    assert "kvm-clock" in available, [f"available: {available}", *kernel]
    # Without kvm-clock a failed boot-time TSC calibration leaves the HPET or
    # ACPI PM timer as the clocksource. Every clock read then traps to the
    # hypervisor and the first boot can overrun the 300-second health window.
    assert current in ("kvm-clock", "tsc"), [f"current: {current}", *kernel]


@pytest.mark.timeout(1200)
def test_app_stack(command, target_name: str) -> None:
    """T2, HC-1: first boot loads images and serves the emoncms application."""
    started, timeline, reason = wait_for_app(command, budget=900.0)
    if not started:
        console = summarize_console(console_log_text(target_name))
        details = [
            f"app did not start: {reason}",
            f"serial console: {console['boots']} boot(s), {console['restarts']} restart(s), "
            f"{console['health_monitor_stops']} health-monitor shutdown(s)",
        ]
        if console["health_monitor_stops"]:
            details.append(
                "The health monitor's 300-second window expired before the app was up, "
                "so it rebooted the guest."
            )
        details.append("last status samples (full timeline: app-start-timeline.txt in the evidence):")
        details.extend(f"  {line}" for line in timeline[-8:])
        save_report_file(target_name, "app-start-timeline.txt", "\n".join(timeline) + "\n")
        if "console lost" not in reason:
            for label, query in (
                ("units", "SYSTEMD_PAGER=cat systemctl status --no-pager -l emonos-app.service "
                          "emonos-preload.service mnt-data.mount var-lib-docker.mount || true"),
                ("preload+health journal", "journalctl --no-pager -o short-monotonic "
                          "-u emonos-health -u emonos-preload -n 40 || true"),
                ("app journal", "journalctl --no-pager -o short-monotonic -u emonos-app -n 30 || true"),
                ("mariadb", "docker logs -t emonos-db-1 2>&1 | tail -40 || true"),
            ):
                try:
                    details.append(f"--- {label}")
                    details.extend(command.run_check(query, timeout=60))
                except Exception as error:
                    details.append(f"diagnostic unavailable: {type(error).__name__}")
        pytest.fail("\n".join(details))
    command.run_check("test ! -e /mnt/data/preload/images.tar")
    command.run_check("test ! -e /mnt/data/preload/images.tar.sha256")
    services = command.run_check(
        "docker compose -f /opt/emonos/docker-compose.yml ps --status running --format '{{.Service}}'"
    )
    assert set(services) == {"web", "db", "redis", "mqtt"}
    assert command.poll_until_success(
        "curl -fsS --max-time 10 http://127.0.0.1/ >/dev/null",
        tries=30,
        timeout=90.0,
        sleepduration=3,
    )

    # This script runs in the guest, avoiding host-side HTTP/DNS assumptions.
    command.run_check(app_check_command(), timeout=120)


@pytest.mark.timeout(1200)
def test_container_crash_restarts_web(command) -> None:
    """T2, HC-1: a web-container crash is restarted and its logs are bounded."""
    started, _, reason = wait_for_app(command)
    assert started, reason
    policy = command.run_check(
        "docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' emonos-web-1"
    )
    assert policy == ["unless-stopped"]
    log_config = json.loads(command.run_check(
        "docker inspect -f '{{json .HostConfig.LogConfig}}' emonos-web-1"
    )[0])
    assert log_config["Config"] == {"max-file": "3", "max-size": "10m"}

    # `docker kill` is an intentional operator stop and suppresses Docker's
    # restart policy. Kill the actual container process to model a crash.
    # Only kill a running container with a real PID. `kill -KILL 0` signals the
    # whole process group, which takes down the console login session and fails
    # every later test with a lost console; the container can briefly report
    # PID 0 while it restarts, so wait for a running state instead.
    killed = command.poll_until_success(
        "pid=\"$(docker inspect -f '{{.State.Pid}}' emonos-web-1)\" "
        "&& test \"${pid:-0}\" -gt 0 && kill -KILL \"$pid\"",
        tries=20, timeout=90.0, sleepduration=3,
    )
    assert killed, command.run_check("docker inspect emonos-web-1")
    recovered = command.poll_until_success(
        "test \"$(docker inspect -f '{{.RestartCount}}' emonos-web-1)\" -ge 1 "
        "&& curl -fsS --max-time 5 http://127.0.0.1/ >/dev/null",
        tries=40, timeout=150.0, sleepduration=3,
    )
    assert recovered, command.run_check("docker inspect emonos-web-1")


@pytest.mark.timeout(600)
def test_ab_layout(command, target_name: str) -> None:
    """T2, ARCH-4: both targets boot A with read-only root and persistent data."""
    command.run_check("grep -q 'rauc.slot=A' /proc/cmdline")
    command.run_check("grep -q ' / squashfs ro,' /proc/mounts")
    command.run_check("grep -q ' /var tmpfs ' /proc/mounts")
    mounts = command.run_check("grep -E ' / | /var | /mnt/data | /var/lib/docker ' /proc/mounts")
    if not any(" /mnt/data ext4 " in mount for mount in mounts):
        status = command.run_check(
            "SYSTEMD_PAGER=cat systemctl status --no-pager mnt-data.mount "
            "emonos-first-boot.service var-lib-docker.mount || true"
        )
        pytest.fail("data mount missing: " + "\n".join([*mounts, *status]))
    command.run_check("grep -q ' /var/lib/docker ' /proc/mounts")
    command.run_check("test -d /mnt/data/emoncms/db")
    command.run_check("test -d /mnt/data/emoncms/phpfina")
    command.run_check("test -d /mnt/data/redis")
    assert command.poll_until_success(
        "test -f /mnt/data/.preload.done", tries=150, timeout=600.0, sleepduration=4
    )
    assert command.run_check("cat /sys/class/block/*/partition | wc -l") == [str(disk_partition_count(target_name))]


@pytest.mark.timeout(180)
def test_persistent_identity_and_ssh(command, target_name: str) -> None:
    """D8: first boot persists a device ID; SSH keys live on the data partition."""
    if not command.poll_until_success(
        "systemctl is-active --quiet emonos-persist.service",
        tries=30, timeout=120.0, sleepduration=4,
    ):
        logs = command.run_check("journalctl --no-pager -u emonos-persist.service -n 30")
        pytest.fail("machine ID persistence failed: " + "\n".join(logs))
    machine_id = command.run_check("cat /etc/machine-id")[0]
    assert len(machine_id) == 32 and all(ch in "0123456789abcdef" for ch in machine_id)
    if target_name == "x86-64-vm":
        stored_id = command.run_check(
            "grub-editenv /mnt/boot/EFI/BOOT/grubenv list | sed -n 's/^MACHINE_ID=//p'"
        )[0]
    elif DEBIAN:
        # Pi tryboot has no bootloader environment: the ID is on the control
        # partition and in the booted slot's cmdline.txt (see emonos-persist).
        stored_id = command.run_check("cat /mnt/boot/machine-id")[0]
    else:
        stored_id = command.run_check("fw_printenv -n MACHINE_ID")[0]
    assert stored_id == machine_id
    command.run_check("mountpoint -q /etc/ssh")
    command.run_check("test -s /mnt/data/ssh/ssh_host_ed25519_key.pub")
    command.run_check("sshd -T | grep -qi '^passwordauthentication no$'")


@pytest.mark.timeout(600)
def test_data_partition_growth(command, target_name: str) -> None:
    """D11: last data partition uses spare media capacity before mounting."""
    if target_name == "x86-64-vm" and not os.environ.get("EMONOS_QEMU_DISK_SIZE"):
        pytest.skip("set EMONOS_QEMU_DISK_SIZE=10G to test repart on a larger VM disk")
    device = data_partition_device(target_name)
    partition_sectors = int(command.run_check(f"cat /sys/class/block/{device}/size")[0])
    # Expect the grown data partition to exceed the 6 GiB runtime minimum.
    assert partition_sectors > 12582912
    blocks = int(command.run_check("df -k /mnt/data | tail -1 | awk '{print $2}'")[0])
    assert blocks > 6 * 1024 * 1024


@pytest.mark.timeout(900)
def test_feed_survives_reboot(command, target) -> None:
    """T3, DATA-2: a PHPFina feed survives a slot-A reboot."""
    if os.environ.get("EMONOS_RUN_REBOOT_TEST") != "1":
        pytest.skip("set EMONOS_RUN_REBOOT_TEST=1 to exercise a guest reboot")

    assert command.poll_until_success(
        "systemctl is-active --quiet emonos-app.service",
        tries=150, timeout=600.0, sleepduration=4,
    )
    command.run_check(app_check_command(), timeout=120)
    feed = command.run_check("find /mnt/data/emoncms/phpfina -name '*.dat' | head -1")[0]
    assert feed
    original = command.run_check(f"sha256sum {feed}")[0]
    machine_id = command.run_check("cat /etc/machine-id")[0]
    host_key = command.run_check("sha256sum /mnt/data/ssh/ssh_host_ed25519_key.pub")[0]
    command.run_check("sync")
    command.console.sendline("systemctl reboot")
    target.deactivate(command)
    # Do not reactivate against the *old* shell prompt before shutdown starts.
    # Wait for a new login prompt, then log in and let ShellDriver reinject run().
    command.console.expect("emonos login: ", timeout=180)
    command.console.sendline("")
    target.activate(command)
    assert command.poll_until_success(
        "systemctl is-active --quiet emonos-app.service",
        tries=90, timeout=360.0, sleepduration=4,
    )
    # The unit is active before the web container accepts connections. Wait for
    # HTTP as test_app_stack does, or the first authenticated request races it.
    assert command.poll_until_success(
        "curl -fsS --max-time 10 http://127.0.0.1/ >/dev/null",
        tries=30, timeout=90.0, sleepduration=3,
    )
    assert command.run_check(f"sha256sum {feed}") == [original]
    assert command.run_check("cat /etc/machine-id") == [machine_id]
    assert command.run_check("sha256sum /mnt/data/ssh/ssh_host_ed25519_key.pub") == [host_key]
    command.run_check(f"grep -q 'systemd.machine_id={machine_id}' /proc/cmdline")
    command.run_check("test -z \"$(systemctl --failed --no-pager --no-legend --plain)\"")
    command.run_check("test -f /mnt/data/.preload.done")
    # Compare durable feed bytes before the mutating app-check posts samples.
    command.run_check(app_check_command(), timeout=120)


def test_harness_contract(repo_root: Path) -> None:
    """T8, TEST-7: one runner selects either target but the same tests directory."""
    runner = (repo_root / "tests/run.sh").read_text()
    assert '"$test_dir"' in runner
    for target in ("x86-64-vm", "rpi4"):
        assert (repo_root / f"tests/targets/{target}.yaml").is_file()
        assert target in runner
    assert "--junitxml=" in runner and "--lg-log=" in runner


@pytest.mark.timeout(1200)
def test_offline_preload(command, target_name: str) -> None:
    """D11/R5: a clean store can start locally tagged preloaded images offline."""
    if os.environ.get("EMONOS_RUN_PRELOAD_TEST") != "1":
        pytest.skip("set EMONOS_RUN_PRELOAD_TEST=1 to run the slow preload test")
    if command.run_check("awk '$2 == \"/\" {print $3}' /proc/mounts") == ["squashfs"]:
        pytest.skip("WP4 boots with the preload already installed on the data partition")
    if target_name != "x86-64-vm":
        pytest.skip("the Pi preload test is recorded in the implementation plan")

    # The writable root is intentionally small. WP4 mounts Docker on the data
    # partition; use tmpfs here to prove that layout before the partition exists.
    command.run_check("systemctl stop docker.socket docker.service containerd.service")
    command.run_check("mount -t tmpfs -o size=2g tmpfs /mnt")
    # docker save stages an additional copy under Docker's temporary directory.
    command.run_check("mount -t tmpfs -o size=3g tmpfs /var/lib/docker")
    command.run_check("mount -t tmpfs -o size=1g tmpfs /var/lib/containerd")
    command.run_check("systemctl start containerd.service docker.service")
    for source, local_tag in PRELOAD_IMAGES.values():
        command.run_check(f"docker pull -q {source}", timeout=600)
        command.run_check(f"docker tag {source} {local_tag}")

    local_tags = " ".join(local_tag for _, local_tag in PRELOAD_IMAGES.values())
    command.run_check(f"docker save -o /mnt/emonos-images.tar {local_tags}", timeout=300)
    archive_size = int(command.run_check("wc -c < /mnt/emonos-images.tar")[0])
    assert archive_size > 1_000_000_000
    command.run_check("docker image rm -f $(docker images -aq)")
    command.run_check("docker system prune -af --volumes")
    assert command.run_check("docker images -q") == []
    command.run_check("docker load -i /mnt/emonos-images.tar", timeout=300)
    for _, local_tag in PRELOAD_IMAGES.values():
        command.run_check(f"docker image inspect {local_tag} >/dev/null")

    compose = "services:\n" + "".join(
        f"  {name}:\n    image: {local_tag}\n    pull_policy: never\n"
        "    entrypoint: [sleep]\n    command: [\"120\"]\n"
        for name, (_, local_tag) in PRELOAD_IMAGES.items()
    )
    encoded = base64.b64encode(compose.encode()).decode()
    command.run_check(f"printf %s {encoded} | base64 -d > /mnt/compose.yml")
    default_route = next(
        route for route in command.run_check("ip route list") if route.startswith("default ")
    )
    command.run_check("ip route del default")
    try:
        command.run_check("docker compose -f /mnt/compose.yml up -d", timeout=120)
        running = command.run_check(
            "docker compose -f /mnt/compose.yml ps --status running --format '{{.Service}}'"
        )
        assert set(running) == set(PRELOAD_IMAGES)
    finally:
        command.run_check(f"ip route replace {default_route}")
        command.run_check("docker compose -f /mnt/compose.yml down")
