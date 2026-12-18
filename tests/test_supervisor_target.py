"""On-target supervisor checks: the daemon runs on both bases and enforces its token."""

import json


def test_supervisor_api_on_target(command) -> None:
    """Issue #14: the supervisor answers /v1/info with its token and refuses requests without it."""
    assert command.poll_until_success(
        "systemctl is-active --quiet emonos-supervisor.service", tries=60, timeout=30.0, sleepduration=1
    )
    sock = "/run/emonos/supervisor.sock"
    token = command.run_check("cat /mnt/data/emonos/supervisor.token")[0].strip()
    assert len(token) == 64
    # Buildroot's busybox has no stat applet; ls -l shows the mode too.
    mode = command.run_check("ls -l /mnt/data/emonos/supervisor.token")[0]
    assert mode.startswith("-rw-------"), mode

    base = f"curl -s -o /dev/null -w '%{{http_code}}' --unix-socket {sock} http://localhost"
    assert command.run_check(f"{base}/v1/operations")[0] == "401"
    assert command.run_check(f"{base}/v1/operations -H 'Authorization: Bearer nope'")[0] == "401"
    assert command.run_check(f"{base}/v1/operations -H 'Authorization: Bearer {token}'")[0] == "200"

    body = command.run_check(
        f"curl -s --unix-socket {sock} -X POST http://localhost/v1/operations/info "
        f"-H 'Authorization: Bearer {token}'"
    )
    info = json.loads("".join(body))["result"]
    assert info["hostname"] == "emonos"
    assert info["supervisor"]


def test_supervisor_system_operations_on_target(command) -> None:
    """Issue #15: rauc.status and services.status answer on the target; power operations are not invoked."""
    token = command.run_check("cat /mnt/data/emonos/supervisor.token")[0].strip()
    sock = "/run/emonos/supervisor.sock"

    def call(op):
        out = command.run_check(
            f"curl -s --unix-socket {sock} -X POST http://localhost/v1/operations/{op} "
            f"-H 'Authorization: Bearer {token}'"
        )
        return json.loads("".join(out))["result"]

    rauc = call("rauc.status")
    assert rauc["booted"]
    assert rauc["slots"]
    services = call("services.status")["services"]
    assert services["emonos-supervisor.service"] == "active"
    ops = json.loads("".join(command.run_check(
        f"curl -s --unix-socket {sock} http://localhost/v1/operations -H 'Authorization: Bearer {token}'"
    )))["operations"]
    assert "system.reboot" in ops and "system.shutdown" in ops


def test_supervisor_app_stack_on_target(command) -> None:
    """Issue #16: app.status reports every container healthy, and app.restart recovers a restarted service."""
    token = command.run_check("cat /mnt/data/emonos/supervisor.token")[0].strip()
    sock = "/run/emonos/supervisor.sock"

    def call(op, body="{}"):
        out = command.run_check(
            f"curl -s --unix-socket {sock} -X POST http://localhost/v1/operations/{op} "
            f"-H 'Authorization: Bearer {token}' -d '{body}'"
        )
        return json.loads("".join(out))

    # A fresh VM may still be starting the stack: wait for it before asserting.
    assert command.poll_until_success(
        f"curl -s --unix-socket {sock} -X POST http://localhost/v1/operations/app.status "
        f"-H 'Authorization: Bearer {token}' | jq -e '.result.healthy'",
        tries=120, timeout=180.0, sleepduration=1,
    )
    status = call("app.status")["result"]
    assert set(status["services"]) == {"web", "db", "redis", "mqtt"}
    assert status["healthy"], status
    # Restarting the cache is safe: nothing persistent changes and the stack recovers.
    assert call("app.restart", '{"service": "redis"}')["result"] == {"restarted": "redis"}
    assert command.poll_until_success(
        f"curl -s --unix-socket {sock} -X POST http://localhost/v1/operations/app.status "
        f"-H 'Authorization: Bearer {token}' | jq -e '.result.healthy'",
        tries=60, timeout=90.0, sleepduration=1,
    )
    assert "error" in call("app.restart", '{"service": "nope"}')
