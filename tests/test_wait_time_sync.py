"""Host-only checks for the bounded first-boot clock-sync wait."""

import os
import subprocess
import time
from pathlib import Path

SCRIPT = (Path(__file__).parents[1]
          / "common/app/rootfs-overlay/usr/libexec/emonos-wait-time-sync")


def run(stamp, limit):
    start = time.monotonic()
    result = subprocess.run(
        [str(SCRIPT), str(limit)], capture_output=True, text=True, timeout=30,
        env={**os.environ, "EMONOS_TIMESYNC_STAMP": str(stamp)},
    )
    return result, time.monotonic() - start


def test_returns_at_once_when_already_synchronised(tmp_path):
    stamp = tmp_path / "synchronized"
    stamp.touch()
    result, elapsed = run(stamp, 30)
    assert result.returncode == 0
    assert elapsed < 3


def test_gives_up_after_the_limit_and_still_succeeds(tmp_path):
    result, elapsed = run(tmp_path / "never", 2)
    assert result.returncode == 0
    assert "continuing" in result.stderr
    assert 2 <= elapsed < 6


def test_returns_as_soon_as_the_stamp_appears(tmp_path):
    stamp = tmp_path / "synchronized"
    proc = subprocess.Popen(
        [str(SCRIPT), "30"], stdout=subprocess.PIPE, text=True,
        env={**os.environ, "EMONOS_TIMESYNC_STAMP": str(stamp)})
    time.sleep(1.5)
    stamp.touch()
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0
    assert "synchronised after" in out
