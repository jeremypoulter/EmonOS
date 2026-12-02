"""Host-only checks of the Raspberry Pi tryboot RAUC bootloader backend."""

import subprocess
from pathlib import Path

import pytest

BACKEND = Path(__file__).parents[1] / "common/ota/rauc-tryboot-backend"
FACTORY = "[all]\ntryboot_a_b=1\nboot_partition=2\n[tryboot]\nboot_partition=2\n"


@pytest.fixture
def ctl(tmp_path):
    (tmp_path / "autoboot.txt").write_text(FACTORY)
    return tmp_path


def backend(ctl, *args, booted="A"):
    cmdline = ctl / "cmdline"
    cmdline.write_text(f"console=ttyS0 rauc.slot={booted} ro\n")
    env = {"EMONOS_BOOT_CONTROL": str(ctl), "EMONOS_CMDLINE": str(cmdline), "PATH": "/usr/bin:/bin"}
    result = subprocess.run([str(BACKEND), *args], env=env, text=True, capture_output=True)
    return result


def run(ctl, *args, booted="A"):
    result = backend(ctl, *args, booted=booted)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_factory_state(ctl):
    assert run(ctl, "get-primary") == "A"
    assert run(ctl, "get-state", "B") == "good"
    assert run(ctl, "get-current", booted="B") == "B"


def test_trial_then_commit(ctl):
    run(ctl, "set-primary", "B")
    assert run(ctl, "get-primary") == "B"
    text = (ctl / "autoboot.txt").read_text()
    assert "[all]\ntryboot_a_b=1\nboot_partition=2\n[tryboot]\nboot_partition=3\n" == text
    # Booted into the trial slot and healthy: commit it.
    run(ctl, "set-state", "B", "good", booted="B")
    assert run(ctl, "get-primary", booted="B") == "B"
    assert "[all]\ntryboot_a_b=1\nboot_partition=3\n" in (ctl / "autoboot.txt").read_text()
    assert not (ctl / "emonos-pending").exists()


def test_failed_trial_is_abandoned(ctl):
    run(ctl, "set-primary", "B")
    run(ctl, "set-state", "B", "bad", booted="A")
    assert run(ctl, "get-primary") == "A"
    assert run(ctl, "get-state", "B") == "bad"
    assert (ctl / "autoboot.txt").read_text() == FACTORY


def test_good_state_on_committed_slot_changes_nothing(ctl):
    run(ctl, "set-state", "A", "good", booted="A")
    assert (ctl / "autoboot.txt").read_text() == FACTORY


def test_rejects_unknown_slot_and_state(ctl):
    assert backend(ctl, "set-primary", "C").returncode != 0
    assert backend(ctl, "set-state", "A", "maybe").returncode != 0
    assert backend(ctl, "bogus").returncode != 0
