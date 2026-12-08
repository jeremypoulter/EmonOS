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


def test_withdrawn_trial_cannot_be_committed_later(ctl):
    run(ctl, "set-primary", "B")
    run(ctl, "set-state", "B", "bad", booted="B")
    # B is still running, but its trial was withdrawn: a late "good" must not commit it.
    run(ctl, "set-state", "B", "good", booted="B")
    assert (ctl / "autoboot.txt").read_text() == FACTORY
    assert run(ctl, "get-primary", booted="B") == "A"


def test_committed_slot_cannot_be_invalidated_during_a_trial(ctl):
    run(ctl, "set-primary", "B")
    result = backend(ctl, "set-state", "A", "bad", booted="B")
    assert result.returncode != 0
    assert "committed slot" in result.stderr
    assert run(ctl, "get-state", "A") == "good"
    # After B commits, A is the inactive slot and can be marked bad for an install.
    run(ctl, "set-state", "B", "good", booted="B")
    run(ctl, "set-state", "A", "bad", booted="B")
    assert run(ctl, "get-state", "A") == "bad"


def test_unusable_committed_partition_leaves_metadata_alone(ctl):
    broken = "[all]\ntryboot_a_b=1\nboot_partition=9\n[tryboot]\nboot_partition=9\n"
    (ctl / "autoboot.txt").write_text(broken)
    result = backend(ctl, "set-primary", "B")
    assert result.returncode != 0
    assert (ctl / "autoboot.txt").read_text() == broken
    assert not (ctl / "emonos-pending").exists()


def test_inline_comments_in_autoboot_are_ignored(ctl):
    (ctl / "autoboot.txt").write_text(
        "[all]\ntryboot_a_b=1\nboot_partition=2     # committed\n[tryboot]\nboot_partition=3  # trial\n"
    )
    assert run(ctl, "get-primary") == "A"


def test_reconcile_clears_a_stale_trial_after_a_plain_reboot(ctl):
    run(ctl, "set-primary", "B")
    assert (ctl / "emonos-pending").exists()
    # Booted A (the committed slot) although B was pending: B never ran.
    run(ctl, "reconcile", booted="A")
    assert not (ctl / "emonos-pending").exists()
    assert run(ctl, "get-primary") == "A"
    assert run(ctl, "get-state", "B") == "bad"
    assert "boot_partition=3" not in (ctl / "autoboot.txt").read_text()


def test_reconcile_keeps_a_trial_that_is_running(ctl):
    run(ctl, "set-primary", "B")
    run(ctl, "reconcile", booted="B")
    assert (ctl / "emonos-pending").exists()
    assert run(ctl, "get-primary") == "B"


def test_reconcile_without_a_pending_trial_does_nothing(ctl):
    before = (ctl / "autoboot.txt").read_text()
    run(ctl, "reconcile", booted="A")
    assert (ctl / "autoboot.txt").read_text() == before
