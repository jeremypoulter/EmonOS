"""Host-only strict-response and bounded health policy tests."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_rollback import reboot_into
from common import app_check_command, boot_banner


OVERLAY = Path(__file__).parents[1] / "common/app/rootfs-overlay"
EXTERNAL = Path(__file__).parents[1] / "buildroot-external"


def test_runtime_tools_are_explicit_and_probe_needs_no_regex_library():
    external = EXTERNAL
    for target in ("emonos_x86_64_vm", "emonos_rpi4"):
        config = (external / f"configs/{target}_defconfig").read_text()
        assert "board/common/busybox-health.config" in config
    assert "CONFIG_TIMEOUT=y" in (external / "board/common/busybox-health.config").read_text()
    assert "select BR2_PACKAGE_JQ" in (external / "Config.in").read_text()
    probe = (OVERLAY / "usr/libexec/emonos-health-probe").read_text()
    # Buildroot jq defaults to --without-oniguruma; do not depend on test().
    assert "test(\"" not in probe


@pytest.mark.parametrize("autonomous", [False, True])
def test_reboot_login_is_owned_by_shell_driver(autonomous):
    events = []
    console = SimpleNamespace(
        sendline=lambda value: events.append(("send", value)),
        expect=lambda value, timeout: events.append(("expect", value)),
    )
    command = SimpleNamespace(console=console, run_check=lambda value: events.append(("run", value)))
    target = SimpleNamespace(
        deactivate=lambda _: events.append(("deactivate",)),
        activate=lambda _: events.append(("activate",)),
    )
    reboot_into(command, target, "A", autonomous=autonomous)
    assert ("send", "root") not in events
    assert events[-2:] == [("send", ""), ("activate",)]
    assert (("send", "systemctl reboot") in events) == (not autonomous)
    assert ("expect", boot_banner("A")) in events


def test_api_key_fallback_does_not_embed_credential_in_command(monkeypatch):
    key = "0123456789abcdef0123456789abcdef"
    monkeypatch.setenv("EMONOS_APP_TEST_API_URL", "http://172.16.1.46:8767")
    monkeypatch.setenv("EMONOS_APP_TEST_APIKEY", key)
    command = app_check_command()
    assert "/app-check-with-key.sh" in command and "/write-key" in command
    assert "$(curl -fsS" in command and key not in command


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@pytest.mark.parametrize("response,success", [
    ([], True),
    ([{"id": "1", "name": "power", "engine": "5"}], True),
    ({"success": False, "message": "invalid key"}, False),
    ([{"name": "power", "engine": 5}], False),
    ([{"id": 1, "name": 42, "engine": 5}], False),
    ("<html>login</html>", False),
])
def test_probe_requires_authenticated_feed_array(tmp_path, response, success):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only JSON probe tests")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable(bin_dir / "systemctl", "#!/bin/sh\nexit 0\n")
    executable(bin_dir / "curl", """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
dest = args[args.index('-o')+1]
if 'feed/list.json' in ' '.join(args):
    body = os.environ['FEED_BODY']
elif '/user/' in ' '.join(args):
    body = json.dumps({'success': True, 'apikey_read': 'a' * 32})
else:
    body = '<html>emoncms</html>'
with open(dest, 'w') as output:
    output.write(body)
""")
    body = response if isinstance(response, str) else json.dumps(response)
    result = subprocess.run([str(OVERLAY / "usr/libexec/emonos-health-probe")],
                            capture_output=True, text=True, env={
        **os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path), "FEED_BODY": body,
    })
    assert (result.returncode == 0) == success, result.stderr


def run_monitor(tmp_path, probe_ok, mark_ok, preload="done", journal_status=0):
    """Run a path-instrumented copy of the monitor on a fake monotonic clock.

    preload: "done" (marker present, as on every boot after the first),
    "finishes-at-<s>" (the marker appears when the clock reaches <s>),
    "failed" (the preload unit failed, no marker) or "hung" (never finishes).
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    counter = tmp_path / "clock"
    counter.write_text("0")
    calls = tmp_path / "calls"
    marker = tmp_path / "preload.done"
    finishes = ""
    if preload == "done":
        marker.write_text("x\n")
    elif preload.startswith("finishes-at-"):
        finishes = preload.removeprefix("finishes-at-")
    environment = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                   "CLOCK": str(counter), "CALLS": str(calls), "MARKER": str(marker),
                   "FINISHES": finishes, "PRELOAD_STATE": "failed" if preload == "failed" else "activating"}
    executable(bin_dir / "cut", """#!/bin/sh
case "$*" in *'/proc/uptime'*) cat "$CLOCK" ;; *) exec /usr/bin/cut "$@" ;; esac
""")
    executable(bin_dir / "sleep", """#!/bin/sh
now=$(($(cat "$CLOCK") + $1))
echo "$now" > "$CLOCK"
if [ -n "$FINISHES" ] && [ "$now" -ge "$FINISHES" ]; then echo x > "$MARKER"; fi
""")
    executable(bin_dir / "sync", "#!/bin/sh\nexit 0\n")
    executable(bin_dir / "timeout", '#!/bin/sh\nshift\nexec "$@"\n')
    executable(bin_dir / "systemctl", """#!/bin/sh
echo "systemctl $*" >> "$CALLS"
case "$*" in 'is-active emonos-preload.service') echo "$PRELOAD_STATE" ;; esac
""")
    # Failure diagnostics must never reach the host's journal or Docker daemon.
    executable(bin_dir / "journalctl", f'#!/bin/sh\necho "journal-marker"\nexit {journal_status}\n')
    executable(bin_dir / "docker", "#!/bin/sh\necho docker-marker\nexit 0\n")
    executable(bin_dir / "curl", "#!/bin/sh\necho 'HTTP/1.1 502 curl-marker'\n")
    if mark_ok == "retry":
        # Fail the first mark-good, succeed afterwards.
        rauc = '#!/bin/sh\necho "rauc $*" >> "$CALLS"\n[ "$(grep -c "rauc " "$CALLS")" -ge 2 ]\n'
    else:
        rauc = f'#!/bin/sh\necho "rauc $*" >> "$CALLS"\nexit {0 if mark_ok else 1}\n'
    executable(bin_dir / "rauc", rauc)
    probe = tmp_path / "probe"
    executable(probe, f'#!/bin/sh\necho "application service not active"\nexit {0 if probe_ok else 1}\n')
    (tmp_path / "version").write_text("0.2.0-broken\n")
    (tmp_path / "cmdline").write_text("root=x rauc.slot=B\n")
    (tmp_path / "boot-id").write_text("test-boot\n")
    text = (OVERLAY / "usr/libexec/emonos-health").read_text()
    # Instrument paths in a temporary test copy, never introduce test controls
    # that can shorten the installed production monitor's 300-second bound.
    for source, destination in {
        "/usr/lib/emonos/version": tmp_path / "version",
        "/proc/cmdline": tmp_path / "cmdline",
        "/proc/sys/kernel/random/boot_id": tmp_path / "boot-id",
        "/mnt/data/health": tmp_path / "health",
        "/mnt/data/.preload.done": marker,
        "/usr/libexec/emonos-health-probe": probe,
        "/run/emonos-health-probe.log": tmp_path / "probe.log",
        "/run/emonos-slot-state": tmp_path / "slot-state",
    }.items():
        assert source in text, source
        text = text.replace(source, str(destination))
    # Append, so the failure reason and the diagnostics block are both kept.
    assert ">/dev/console" in text
    text = text.replace(">/dev/console", f">>{tmp_path / 'console'}")
    monitor = tmp_path / "monitor"
    executable(monitor, text)
    result = subprocess.run([str(monitor)], env=environment, capture_output=True, text=True)
    return result, tmp_path / "health", calls.read_text() if calls.exists() else ""


@pytest.mark.parametrize("probe_ok,mark_ok,outcome,elapsed", [
    (True, True, "good", 0), (True, False, "failed", 300),
    (False, True, "failed", 300),
])
def test_monitor_commit_failure_and_monotonic_deadline(tmp_path, probe_ok, mark_ok, outcome, elapsed):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only health policy tests")
    result, health, commands = run_monitor(tmp_path, probe_ok, mark_ok)
    assert result.returncode == (0 if outcome == "good" else 1), result.stderr
    record_path = health / ("last-good.json" if outcome == "good" else "failures/test-boot.json")
    record = json.loads(record_path.read_text())
    assert record["elapsed_seconds"] == elapsed
    assert record["preload_wait_seconds"] == 0
    assert record["outcome"] == outcome
    assert record["slot"] == "B" and record["version"] == "0.2.0-broken"
    assert ("rauc status mark-good" in commands) == probe_ok
    assert ("systemctl reboot" in commands) == (outcome != "good")
    failures = health / "failures"
    if outcome == "good":
        assert not list(failures.glob("test-boot.*"))
    else:
        # The data partition keeps what the console cannot: web log, HTTP error, probe error.
        assert "docker-marker" in (failures / "test-boot.web.log").read_text()
        assert "curl-marker" in (failures / "test-boot.http.txt").read_text()
        probe_log = (failures / "test-boot.probe.log").read_text()
        # The log holds the last command's output: the probe, or RAUC's mark-good.
        assert ("application service not active" in probe_log) == (not probe_ok)
    # With the preload marker present the monitor never waits on the preload.
    assert "is-active emonos-preload" not in commands
    if probe_ok and not mark_ok:
        assert record["reason"].startswith("RAUC mark-good failed")
    state = (tmp_path / "slot-state").read_text().strip()
    assert state == ("committed" if outcome == "good" else "pending")
    # Failures put their reason, then the diagnostics, on the console; healthy
    # boots stay quiet.
    console = tmp_path / "console"
    console_text = console.read_text() if console.exists() else ""
    if outcome == "good":
        assert console_text == ""
    else:
        assert f"failed after {elapsed}s: {record['reason']}" in console_text
        assert "emonos-app state:" in console_text
        assert "journal-marker" in console_text and "docker-marker" in console_text


def test_failing_journalctl_does_not_stop_docker_diagnostics_or_reboot(tmp_path):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only health policy tests")
    result, health, commands = run_monitor(tmp_path, False, True, journal_status=1)
    assert result.returncode == 1, result.stderr
    assert "docker-marker" in (tmp_path / "console").read_text()
    assert "systemctl reboot" in commands


@pytest.mark.parametrize("preload,probe_ok,outcome,waited,elapsed,reason", [
    # First boot: a 700 s load is waited for, then the app window starts.
    ("finishes-at-700", True, "good", 700, 0, None),
    # The 300 s application window starts after the load, not at boot.
    ("finishes-at-700", False, "failed", 700, 300, "application service not active"),
    # A failed preload ends the wait at once; the app window then fails.
    ("failed", False, "failed", 0, 300, "application service not active"),
    # Docker or the preload never finishing still ends in the failure path.
    ("hung", True, "failed", 3600, 0, "first-boot image preload did not finish within 3600 seconds"),
])
def test_monitor_waits_for_first_boot_preload_within_its_bound(tmp_path, preload, probe_ok, outcome, waited, elapsed, reason):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only health policy tests")
    result, health, commands = run_monitor(tmp_path, probe_ok, True, preload)
    assert result.returncode == (0 if outcome == "good" else 1), result.stderr
    record_path = health / ("last-good.json" if outcome == "good" else "failures/test-boot.json")
    record = json.loads(record_path.read_text())
    assert record["outcome"] == outcome
    assert record["elapsed_seconds"] == elapsed
    assert record["preload_wait_seconds"] == waited
    if reason:
        assert record["reason"] == reason
    assert ("systemctl reboot" in commands) == (outcome != "good")
    if preload == "hung":
        assert "rauc status mark-good" not in commands


def test_health_unit_is_not_ordered_after_docker_or_preload():
    unit = (OVERLAY / "etc/systemd/system/emonos-health.service").read_text()
    ordering = " ".join(line for line in unit.splitlines()
                        if line.split("=")[0] in {"After", "Requires", "Wants", "BindsTo", "Requisite"})
    assert "emonos-preload" not in ordering and "docker" not in ordering
    assert "FailureAction=reboot" in unit


def test_transient_mark_good_failure_is_retried_and_commits(tmp_path):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only health policy tests")
    result, health, commands = run_monitor(tmp_path, True, "retry")
    assert result.returncode == 0, result.stderr
    assert commands.count("rauc status mark-good") == 2
    assert "systemctl reboot" not in commands
    assert (tmp_path / "slot-state").read_text().strip() == "committed"
    assert json.loads((health / "last-good.json").read_text())["elapsed_seconds"] == 5


def test_monitor_keeps_only_the_newest_five_failure_captures(tmp_path):
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only health policy tests")
    failures = tmp_path / "health" / "failures"
    failures.mkdir(parents=True)
    for day in range(1, 8):
        for suffix in ("json", "web.log"):
            old = failures / f"old{day}.{suffix}"
            old.write_text("x")
            stamp = 1_700_000_000 + day * 86_400
            os.utime(old, (stamp, stamp))
    result, health, _ = run_monitor(tmp_path, probe_ok=False, mark_ok=True)
    assert result.returncode == 1, result.stderr
    names = {path.name for path in (health / "failures").iterdir()}
    # The newest five failures stay: this boot and old7 down to old4.
    assert {"test-boot.json", "test-boot.web.log"} <= names
    for day in range(4, 8):
        assert {f"old{day}.json", f"old{day}.web.log"} <= names
    assert not any(name.startswith(f"old{day}.") for day in range(1, 4) for name in names)


def test_probe_logs_in_once_and_reuses_the_cached_key(tmp_path):
    """Issue 119: emoncms allows 10 logins per 15 minutes, so only the first probe may log in."""
    if not shutil.which("jq"):
        pytest.skip("install jq for host-only JSON probe tests")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable(bin_dir / "systemctl", "#!/bin/sh\nexit 0\n")
    executable(bin_dir / "curl", """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
dest = args[args.index('-o')+1]
joined = ' '.join(args)
if 'feed/list.json' in joined:
    body = '[]' if 'apikey=' + 'a' * 32 in joined else '{"success": false}'
elif '/user/auth.json' in joined:
    with open(os.environ['LOGIN_LOG'], 'a') as log:
        log.write('login\\n')
    body = json.dumps({'success': True, 'apikey_read': 'a' * 32})
else:
    body = '<html>emoncms</html>'
with open(dest, 'w') as output:
    output.write(body)
""")
    key_file = tmp_path / "probe-api-key"
    login_log = tmp_path / "logins"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(tmp_path),
           "EMONOS_HEALTH_KEY_FILE": str(key_file), "LOGIN_LOG": str(login_log)}
    env.pop("EMONOS_APP_TEST_APIKEY", None)
    probe = str(OVERLAY / "usr/libexec/emonos-health-probe")
    for _ in range(3):
        assert subprocess.run([probe], capture_output=True, text=True, env=env).returncode == 0
    assert login_log.read_text().count("login") == 1
    assert key_file.read_text().strip() == "a" * 32
    # A cached key that stops working is dropped so the next probe logs in again.
    key_file.write_text("b" * 32 + "\n")
    assert subprocess.run([probe], capture_output=True, text=True, env=env).returncode != 0
    assert not key_file.exists()
    assert subprocess.run([probe], capture_output=True, text=True, env=env).returncode == 0
    assert login_log.read_text().count("login") == 2
