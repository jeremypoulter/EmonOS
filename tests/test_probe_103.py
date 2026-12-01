"""Issue #103 probe (temporary, not part of the suite).

Boots the factory image exactly as the suite does, starts a guest-side sampler
on a virtio-serial channel, and times the first-boot milestones on the host.
"""

import base64
import json
import os
import time
from pathlib import Path

import pytest

from common import report_directory


pytestmark = pytest.mark.skipif(
    os.environ.get("EMONOS_RUN_PROBE_103") != "1", reason="issue #103 probe only"
)


def _push_file(command, local: Path, remote: str) -> None:
    data = base64.b64encode(local.read_bytes()).decode()
    command.run_check(f": > {remote}.b64", timeout=120)
    for start in range(0, len(data), 900):
        command.run_check(f"printf %s '{data[start:start + 900]}' >> {remote}.b64", timeout=120)
    command.run_check(f"base64 -d {remote}.b64 > {remote} && chmod +x {remote}", timeout=120)


def test_probe_first_boot(command, target_name: str) -> None:
    report = report_directory(target_name)
    report.mkdir(parents=True, exist_ok=True)
    started = float(os.environ.get("EMONOS_PROBE_T0", time.time()))
    milestones = {"login": time.time() - started}

    def save() -> None:
        (report / "milestones.json").write_text(json.dumps(milestones, indent=1))

    sampler = Path(__file__).parents[1] / "ci/probe-103/guest-sampler.sh"
    _push_file(command, sampler, "/run/probe-sampler.sh")
    command.run_check("setsid /run/probe-sampler.sh < /dev/null > /dev/null 2>&1 &", timeout=120)
    milestones["sampler"] = time.time() - started
    save()

    deadline = time.time() + float(os.environ.get("EMONOS_PROBE_BUDGET", "2100"))
    while time.time() < deadline:
        try:
            out, _, _ = command.run(
                "echo preload=$(test -f /mnt/data/.preload.done && echo done || echo pending) "
                "health=$(systemctl is-active emonos-health) up=$(cut -d' ' -f1 /proc/uptime)",
                timeout=300,
            )
        except Exception as error:  # noqa: BLE001 - record and stop on a lost shell
            milestones["error"] = repr(error)
            save()
            raise
        line = " ".join(out)
        if "up=" in line:
            milestones.setdefault("clock", []).append(
                [round(time.time() - started, 2), float(line.rsplit("up=", 1)[1].split()[0])])
        if "preload=done" in line and "preload" not in milestones:
            milestones["preload"] = time.time() - started
        if "health=active" in line:
            milestones["health"] = time.time() - started
            break
        if "health=failed" in line:
            milestones["health_failed"] = time.time() - started
            break
        save()
        time.sleep(10)
    save()

    for name, cmd in [
        ("kernel", "journalctl -k -b -o short-monotonic --no-pager | head -n 400"),
        ("services", "journalctl -b -o short-monotonic --no-pager -u emonos-preload "
                     "-u emonos-health -u emonos-app -u docker | tail -n 120"),
        ("interrupts", "cat /proc/interrupts"),
        ("cmdline", "cat /proc/cmdline; uname -a; cat /sys/devices/system/clocksource/clocksource0/*"),
    ]:
        try:
            out, _, _ = command.run(cmd, timeout=600)
            (report / f"guest-{name}.txt").write_text("\n".join(out) + "\n")
        except Exception as error:  # noqa: BLE001 - best effort evidence
            (report / f"guest-{name}.txt").write_text(repr(error))
    milestones["done"] = time.time() - started
    save()
    assert "health" in milestones, milestones
