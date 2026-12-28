"""Host-only checks for the single-pass verify-and-load preload script."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = (Path(__file__).parents[1]
          / "common/app/rootfs-overlay/usr/libexec/emonos-preload")
REQUIRED_TOOLS = ("mkfifo", "tee", "sha256sum", "awk", "mktemp")


def run_preload(tmp_path, archive: bytes, checksum: str, docker_exit: int = 0,
                unreadable: bool = False, interrupt_after_load: bool = False):
    missing = [tool for tool in REQUIRED_TOOLS if not shutil.which(tool)]
    if missing:
        pytest.skip(f"host lacks {', '.join(missing)}")
    data = tmp_path / "data"
    (data / "preload").mkdir(parents=True)
    (tmp_path / "run").mkdir()
    (data / "preload/images.tar").write_bytes(archive)
    if unreadable:
        (data / "preload/images.tar").chmod(0)
    (data / "preload/images.tar.sha256").write_text(checksum + "\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    received = tmp_path / "received.tar"
    docker = bin_dir / "docker"
    docker.write_text(f'#!/bin/sh\ncat > "{received}"\nexit {docker_exit}\n')
    docker.chmod(0o755)
    text = SCRIPT.read_text().replace("/mnt/data", str(data)).replace("/run/", f"{tmp_path}/run/")
    if interrupt_after_load:
        wait = 'wait "$hasher" || hash_status=$?'
        assert wait in text
        text = text.replace(wait, wait + '\nkill -KILL $$', 1)
    script = tmp_path / "preload"
    script.write_text(text)
    script.chmod(0o755)
    result = subprocess.run(
        [str(script)], capture_output=True, text=True, timeout=15,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    return result, data, received


def test_matching_archive_is_loaded_once_and_removed(tmp_path):
    archive = os.urandom(300_000)
    result, data, received = run_preload(tmp_path, archive, hashlib.sha256(archive).hexdigest())
    assert result.returncode == 0, result.stderr
    assert received.read_bytes() == archive
    assert (data / ".preload.done").exists()
    assert not (data / "preload/images.tar").exists()
    assert not (data / "preload/images.tar.sha256").exists()
    assert not list((tmp_path / "run").iterdir())


def test_checksum_mismatch_fails_and_keeps_the_archive(tmp_path):
    archive = os.urandom(10_000)
    result, data, _ = run_preload(tmp_path, archive, "0" * 64)
    assert result.returncode == 2
    assert "checksum mismatch" in result.stderr
    assert not (data / ".preload.done").exists()
    assert (data / "preload/images.tar").read_bytes() == archive


def test_load_failure_is_not_marked_done(tmp_path):
    archive = os.urandom(10_000)
    result, data, _ = run_preload(tmp_path, archive, hashlib.sha256(archive).hexdigest(),
                                  docker_exit=1)
    assert result.returncode != 0
    assert not (data / ".preload.done").exists()
    assert (data / "preload/images.tar").exists()


def test_interruption_after_load_preserves_archive_and_retry_completes(tmp_path):
    archive = os.urandom(100_000)
    checksum = hashlib.sha256(archive).hexdigest()
    result, data, received = run_preload(
        tmp_path, archive, checksum, interrupt_after_load=True,
    )
    assert result.returncode == -9
    assert received.read_bytes() == archive
    assert not (data / ".preload.done").exists()
    assert (data / "preload/images.tar").read_bytes() == archive

    script = tmp_path / "preload"
    script.write_text(SCRIPT.read_text().replace("/mnt/data", str(data)).replace(
        "/run/", f"{tmp_path}/run/",
    ))
    script.chmod(0o755)
    result = subprocess.run(
        [str(script)], capture_output=True, text=True, timeout=15,
        env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
    )
    assert result.returncode == 0, result.stderr
    assert (data / ".preload.done").read_text().strip() == checksum
    assert not (data / "preload/images.tar").exists()


def test_committed_preload_cleans_archive_left_by_interruption(tmp_path):
    archive = os.urandom(10_000)
    checksum = hashlib.sha256(archive).hexdigest()
    result, data, _ = run_preload(tmp_path, archive, checksum)
    assert result.returncode == 0, result.stderr

    # Model power loss after the durable marker rename but before archive
    # deletion: the unit must run, trust the marker, and reclaim the archive.
    (data / "preload/images.tar").write_bytes(archive)
    (data / "preload/images.tar.sha256").write_text(checksum + "\n")
    script = tmp_path / "preload"
    script.write_text(SCRIPT.read_text().replace("/mnt/data", str(data)).replace(
        "/run/", f"{tmp_path}/run/",
    ))
    script.chmod(0o755)
    result = subprocess.run(
        [str(script)], capture_output=True, text=True, timeout=15,
        env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
    )
    assert result.returncode == 0, result.stderr
    assert not (data / "preload/images.tar").exists()
    assert not (data / "preload/images.tar.sha256").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_archive_fails_instead_of_hanging(tmp_path):
    # The archive passes the existence check but cannot be opened. The hasher
    # must not be left blocked on its FIFO, which would hang the unit.
    archive = os.urandom(10_000)
    try:
        result, data, _ = run_preload(
            tmp_path, archive, hashlib.sha256(archive).hexdigest(), unreadable=True,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("emonos-preload hung when the archive could not be opened")
    assert result.returncode != 0
    assert not (data / ".preload.done").exists()


def test_first_boot_trims_data_partition_before_loading():
    """The preload unit trims /mnt/data only on a factory first boot, and never fails on it."""
    unit = (Path(__file__).parents[1]
            / "common/app/rootfs-overlay/etc/systemd/system/emonos-preload.service").read_text()
    pre = [line for line in unit.splitlines()
           if line.startswith("ExecStartPre=") and "fstrim" in line]
    assert len(pre) == 1
    assert pre[0].startswith("ExecStartPre=-")
    assert "test -e /mnt/data/.preload.done ||" in pre[0]
    assert "/mnt/data" in pre[0]


def test_first_boot_waits_for_the_clock_before_loading():
    """The load starts after the first clock step, on a factory first boot only (#97)."""
    unit = (SCRIPT.parents[2] / "etc/systemd/system/emonos-preload.service").read_text()
    pre = [line for line in unit.splitlines()
           if line.startswith("ExecStartPre=") and "emonos-wait-time-sync" in line]
    assert len(pre) == 1
    assert not pre[0].startswith("ExecStartPre=-")  # the helper itself always exits 0
    assert "test -e /mnt/data/.preload.done ||" in pre[0]
    assert (SCRIPT.parent / "emonos-wait-time-sync").stat().st_mode & 0o111


def test_unit_retries_the_load_but_not_a_checksum_mismatch(tmp_path):
    """A clock step during the first load fails it once; the unit retries on the new clock."""
    unit = (SCRIPT.parents[2] / "etc/systemd/system/emonos-preload.service").read_text()
    line = next(l for l in unit.splitlines() if l.startswith("ExecStart=/bin/sh -c"))
    command = line.split("'")[1]
    state = tmp_path / "state"
    fake = tmp_path / "emonos-preload"
    fake.write_text(f'#!/bin/sh\necho x >> "{state}"\nexit "$(cat "{tmp_path}/codes" | sed -n "$(wc -l < "{state}")p")"\n')
    fake.chmod(0o755)
    def run(codes):
        state.write_text("")
        (tmp_path / "codes").write_text("\n".join(map(str, codes)) + "\n")
        body = command.replace("/usr/libexec/emonos-preload", str(fake)).replace("sleep 5", "true")
        result = subprocess.run(["sh", "-c", body], capture_output=True)
        return result.returncode, len(state.read_text().split())
    assert run([1, 0]) == (0, 2)
    assert run([1, 1, 1]) == (1, 3)
    assert run([2]) == (2, 1)
