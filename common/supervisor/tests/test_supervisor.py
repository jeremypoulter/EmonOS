"""Host-only tests for the supervisor: no image, repo or target needed."""

import http.client
import json
import logging
import socket
import threading
from pathlib import Path

import pytest


from emonos_supervisor import auth
from emonos_supervisor.registry import Registry
from emonos_supervisor.server import Server
from emonos_supervisor.operations import registry as builtin


class UnixConn(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost")
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.path)


@pytest.fixture
def api(tmp_path):
    reg = Registry()
    reg.register("echo", kind="write")(lambda p: {"got": p})
    reg.register("boom")(lambda p: 1 / 0)
    sock = str(tmp_path / "s.sock")
    server = Server(sock, reg, "secret")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield sock
    server.shutdown()
    server.server_close()


def call(sock, method, path, body=None, token="secret"):
    conn = UnixConn(sock)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    conn.request(method, path, json.dumps(body) if body is not None else None, headers)
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    return resp.status, data


def test_requires_token(api):
    assert call(api, "GET", "/v1/operations", token=None)[0] == 401
    assert call(api, "GET", "/v1/operations", token="wrong")[0] == 401
    assert call(api, "POST", "/v1/operations/echo", {}, token="wrong")[0] == 401


def test_lists_and_calls_allow_listed_operations(api):
    assert call(api, "GET", "/v1/operations")[1]["operations"] == ["boom", "echo"]
    assert call(api, "POST", "/v1/operations/echo", {"a": 1}) == (200, {"result": {"got": {"a": 1}}})


def test_unknown_operation_and_paths_rejected(api):
    assert call(api, "POST", "/v1/operations/sh", {"cmd": "id"})[0] == 404
    assert call(api, "POST", "/v1/operations/../etc", {})[0] == 404
    assert call(api, "GET", "/v0/operations")[0] == 404


def test_bad_body_and_failures_do_not_leak(api):
    assert call(api, "POST", "/v1/operations/echo", [1])[0] == 400
    status, data = call(api, "POST", "/v1/operations/boom", {})
    assert status == 500 and "division" not in json.dumps(data)


def test_every_call_is_audited(api, caplog):
    with caplog.at_level(logging.INFO, logger="emonos.supervisor.audit"):
        call(api, "POST", "/v1/operations/echo", {})
        call(api, "GET", "/v1/operations", token="wrong")
    text = caplog.text
    assert "op=echo status=200" in text and "status=401" in text


def test_socket_is_not_world_accessible(api):
    assert (Path(api).stat().st_mode & 0o007) == 0


def test_token_is_private_and_stable(tmp_path):
    path = str(tmp_path / "d/token")
    first = auth.load_or_create_token(path)
    assert auth.load_or_create_token(path) == first
    assert (Path(path).stat().st_mode & 0o777) == 0o600
    assert auth.check(first, f"Bearer {first}") and not auth.check(first, first)


def test_builtin_info_operation():
    assert "info" in builtin.names()
    assert builtin.call("info")["supervisor"]



def test_rejections_are_audited_and_do_not_poison_the_connection(api, caplog):
    with caplog.at_level(logging.INFO, logger="emonos.supervisor.audit"):
        conn = UnixConn(api)
        conn.request("POST", "/v1/operations/echo", "{}", {"Authorization": "Bearer wrong"})
        assert conn.getresponse().status == 401
        conn.close()
        conn = UnixConn(api)
        conn.request("DELETE", "/v1/operations/echo", None, {"Authorization": "Bearer secret"})
        assert conn.getresponse().status == 501
        conn.close()
    assert "DELETE" in caplog.text and "status=501" in caplog.text


def test_deeply_nested_json_is_a_bad_request(api):
    assert call(api, "POST", "/v1/operations/echo", None)[0] == 200
    conn = UnixConn(api)
    conn.request("POST", "/v1/operations/echo", "[" * 3000 + "]" * 3000, {"Authorization": "Bearer secret"})
    assert conn.getresponse().status == 400


def test_token_in_cwd_and_existing_file_mode(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert auth.load_or_create_token("t.token")
    loose = tmp_path / "loose"
    loose.write_text("")
    loose.chmod(0o644)
    auth.load_or_create_token(str(loose))
    assert (loose.stat().st_mode & 0o777) == 0o600


def test_rejected_request_keeps_connection_usable(api):
    conn = UnixConn(api)
    conn.request("POST", "/v1/operations/echo", "{}", {"Authorization": "Bearer wrong"})
    resp = conn.getresponse()
    assert resp.status == 401
    resp.read()
    sock = conn.sock
    conn.request("POST", "/v1/operations/echo", "{}", {"Authorization": "Bearer secret"})
    assert conn.getresponse().status == 200
    assert conn.sock is sock
    conn.close()


def test_stalled_partial_body_times_out(api, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="emonos.supervisor.audit")
    from emonos_supervisor import server
    monkeypatch.setattr(server._Handler, "timeout", 0.5)
    monkeypatch.setattr(server, "BODY_DEADLINE", 0.5)
    raw = socket.socket(socket.AF_UNIX)
    raw.connect(api)
    raw.sendall(b"POST /v1/operations/echo HTTP/1.1\r\nAuthorization: Bearer wrong\r\nContent-Length: 2\r\n\r\n{")
    raw.settimeout(5)
    try:
        assert raw.recv(1) == b""  # server gave up and closed
    except ConnectionResetError:
        pass  # a reset is also a close
    raw.close()
    assert any("status=401" in r.getMessage() and "drain=timeout" in r.getMessage() for r in caplog.records)


def test_slow_trickle_body_hits_total_deadline(api, monkeypatch):
    import time
    from emonos_supervisor import server
    monkeypatch.setattr(server, "BODY_DEADLINE", 0.6)
    raw = socket.socket(socket.AF_UNIX)
    raw.connect(api)
    raw.sendall(b"POST /v1/operations/echo HTTP/1.1\r\nAuthorization: Bearer wrong\r\nContent-Length: 20\r\n\r\n")
    raw.settimeout(5)
    start = time.monotonic()
    try:
        for _ in range(20):  # one byte every 0.2s: never idle for the 10s socket timeout
            raw.sendall(b"x")
            time.sleep(0.2)
    except OSError:
        pass  # server closed on us
    try:
        assert raw.recv(1) == b""
    except ConnectionResetError:
        pass  # closing with unread bytes may reset instead of a clean FIN
    assert time.monotonic() - start < 4
    raw.close()


class _Result:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode = stdout, returncode


def test_system_operations_use_fixed_argv(monkeypatch):
    from emonos_supervisor import operations
    calls = []

    def fake(argv, timeout=15):
        calls.append(argv)
        if argv[0] == "rauc":
            return _Result(json.dumps({"compatible": "emonos-x86-64-vm", "booted": "A", "boot_primary": "A",
                                       "slots": [{"rootfs.0": {"state": "booted"}}], "extra": 1}))
        return _Result("active\n" if argv[-1] != "rauc.service" else "inactive\n", 0 if argv[-1] != "rauc.service" else 3)

    monkeypatch.setattr(operations, "run_command", fake)
    status = operations.registry.call("rauc.status")
    assert status["booted"] == "A" and "extra" not in status
    services = operations.registry.call("services.status")["services"]
    assert services["docker.service"] == "active" and services["rauc.service"] == "inactive"
    assert set(services) == set(operations.SERVICES)
    # Every command is a literal argv list drawn from this fixed set.
    assert all(argv[0] in ("rauc", "systemctl") for argv in calls)


def test_rauc_failure_is_an_error_not_garbage(monkeypatch):
    from emonos_supervisor import operations
    monkeypatch.setattr(operations, "run_command", lambda argv, timeout=15: _Result("", 1))
    with pytest.raises(RuntimeError):
        operations.registry.call("rauc.status")


def test_power_operations_are_delayed_and_write_kind(monkeypatch):
    from emonos_supervisor import operations
    ran = []
    monkeypatch.setattr(operations, "POWER_DELAY_S", 0.05)
    monkeypatch.setattr(operations, "run_command", lambda argv, timeout=15: ran.append(argv) or _Result())
    assert operations.registry.get("system.reboot").kind == "write"
    assert operations.registry.get("system.shutdown").kind == "write"
    assert operations.registry.call("system.reboot")["action"] == "reboot"
    assert not ran  # not before the response can be sent
    import time
    time.sleep(0.3)
    assert ran == [["systemctl", "reboot"]]


def test_app_status_parses_docker_ps(monkeypatch):
    from emonos_supervisor import operations
    out = ("web\trunning\tUp 3 minutes\n"
           "db\trunning\tUp 3 minutes (healthy)\n"
           "redis\trunning\tUp 3 minutes (healthy)\n"
           "mqtt\texited\tExited (1) 5 seconds ago\n"
           "other\trunning\tUp\n")
    seen = []
    monkeypatch.setattr(operations, "run_command", lambda argv, timeout=15: seen.append(argv) or _Result(out))
    status = operations.registry.call("app.status")
    assert status["services"]["db"] == {"state": "running", "health": "healthy"}
    assert status["services"]["web"] == {"state": "running", "health": "none"}
    assert status["services"]["mqtt"]["state"] == "exited"
    assert "other" not in status["services"]
    assert status["healthy"] is False
    assert seen[0][:3] == ["docker", "ps", "-a"]


def test_app_status_flags_unhealthy_and_missing(monkeypatch):
    from emonos_supervisor import operations
    out = "web\trunning\tUp 1 minute (unhealthy)\n"
    monkeypatch.setattr(operations, "run_command", lambda argv, timeout=15: _Result(out))
    status = operations.registry.call("app.status")
    assert status["services"]["web"]["health"] == "unhealthy"
    assert status["services"]["db"]["state"] == "missing"
    assert status["healthy"] is False


def test_app_restart_uses_fixed_argv_and_allow_list(monkeypatch):
    from emonos_supervisor import operations
    from emonos_supervisor.registry import InvalidParams
    calls = []

    def fake(argv, timeout=15):
        calls.append(argv)
        return _Result("abc123\n" if argv[:3] == ["docker", "ps", "-a"] else "abc123\n")

    monkeypatch.setattr(operations, "run_command", fake)
    assert operations.registry.get("app.restart").kind == "write"
    assert operations.registry.call("app.restart", {"service": "db"}) == {"restarted": "db"}
    assert calls[-1] == ["docker", "restart", "--time", "90", "abc123"]
    operations.registry.call("app.restart", {"service": "web"})
    assert calls[-1][:4] == ["docker", "restart", "--time", "10"]
    for bad in ({}, {"service": "rauc"}, {"service": "web; reboot"}, {"service": ["web"]}):
        with pytest.raises(InvalidParams):
            operations.registry.call("app.restart", bad)
    assert all(argv[0] == "docker" for argv in calls)
    lookup = next(a for a in calls if a[:2] == ["docker", "ps"])
    assert "-a" not in lookup and "status=running" in lookup   # never starts a stopped container


def test_app_restart_needs_exactly_one_container(monkeypatch):
    from emonos_supervisor import operations
    monkeypatch.setattr(operations, "run_command", lambda argv, timeout=15: _Result(""))
    with pytest.raises(RuntimeError):
        operations.registry.call("app.restart", {"service": "web"})


def test_invalid_params_are_a_400(tmp_path):
    from emonos_supervisor.registry import InvalidParams

    reg = Registry()

    def strict(params):
        raise InvalidParams("service must be one of web")

    reg.register("strict", kind="write")(strict)
    sock = str(tmp_path / "s.sock")
    server = Server(sock, reg, "secret")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, data = call(sock, "POST", "/v1/operations/strict", {})
    finally:
        server.shutdown()
        server.server_close()
    assert status == 400 and "service must be one of web" in data["error"]


def _monitor(statuses, clock, **kw):
    from emonos_supervisor.monitor import Monitor
    restarts = []
    state = {"services": statuses}
    mon = Monitor(lambda _p: state, lambda p: restarts.append(p["service"]),
                  start_grace=0, clock=lambda: clock[0], **kw)
    return mon, restarts, state


def _svc(**health):
    return {n: {"state": "running", "health": health.get(n, "healthy")}
            for n in ("web", "db", "redis", "mqtt")}


def test_monitor_restarts_after_consecutive_bad_checks_then_gives_up():
    clock = [1000.0]
    mon, restarts, _ = _monitor(_svc(web="unhealthy"), clock, unhealthy_checks=2, max_restarts=2)
    for _ in range(12):
        clock[0] += 30
        mon.check()
    assert restarts == ["web", "web"]            # bounded, then stops
    assert "web" in mon.snapshot()["flagged"]
    assert mon.check() == []                     # flagged: no more restarts


def test_monitor_ignores_transient_and_starting_and_recovers():
    clock = [1000.0]
    mon, restarts, state = _monitor(_svc(web="unhealthy"), clock, unhealthy_checks=3)
    mon.check(); mon.check()
    state["services"] = _svc(web="starting")
    mon.check(); mon.check(); mon.check()
    assert restarts == []
    state["services"] = _svc(web="unhealthy")
    mon.check(); mon.check(); mon.check()
    assert restarts == ["web"]


def test_monitor_flag_clears_on_recovery_and_window_expires():
    clock = [1000.0]
    mon, restarts, state = _monitor(_svc(db="unhealthy"), clock, unhealthy_checks=1,
                                    max_restarts=1, window=100)
    mon.check(); mon.check()
    assert restarts == ["db"] and "db" in mon.snapshot()["flagged"]
    state["services"] = _svc()
    mon.check()
    assert mon.snapshot()["flagged"] == {}
    clock[0] += 200
    state["services"] = _svc(db="unhealthy")
    mon.check()
    assert restarts == ["db", "db"]


def test_monitor_survives_status_and_restart_errors():
    from emonos_supervisor.monitor import Monitor
    def boom(_p):
        raise RuntimeError("docker ps failed")
    assert Monitor(boom, boom).check() == []
    mon = Monitor(lambda _p: {"services": _svc(web="unhealthy")}, boom,
                  start_grace=0, unhealthy_checks=1)
    assert mon.check() == []


def test_monitor_waits_out_the_start_grace():
    from emonos_supervisor.monitor import Monitor
    clock = [0.0]
    restarts = []
    mon = Monitor(lambda _p: {"services": _svc(web="unhealthy")}, lambda p: restarts.append(p),
                  unhealthy_checks=1, start_grace=300, clock=lambda: clock[0])
    mon.check()
    assert restarts == []
    clock[0] = 301
    mon.check()
    assert len(restarts) == 1


def test_monitor_leaves_stopped_containers_to_docker():
    clock = [1000.0]
    stopped = {n: {"state": "exited", "health": "none"} for n in ("web", "db", "redis", "mqtt")}
    mon, restarts, _ = _monitor(stopped, clock, unhealthy_checks=1)
    for _ in range(5):
        clock[0] += 30
        mon.check()
    assert restarts == []                        # a deliberate stop stays stopped
    assert set(mon.snapshot()["flagged"]) == {"web", "db", "redis", "mqtt"}   # but is flagged
    assert mon.snapshot()["restarts_in_window"] == {}


def test_monitor_keeps_flag_while_service_is_only_starting():
    clock = [1000.0]
    mon, _, state = _monitor(_svc(web="unhealthy"), clock, unhealthy_checks=1, max_restarts=1)
    mon.check(); mon.check()
    assert "web" in mon.snapshot()["flagged"]
    state["services"] = _svc(web="starting")
    mon.check()
    assert "web" in mon.snapshot()["flagged"]    # not cleared until healthy
    state["services"] = _svc()
    mon.check()
    assert mon.snapshot()["flagged"] == {}


def test_monitor_restart_does_not_hold_the_lock_and_stamps_each_attempt():
    from emonos_supervisor.monitor import Monitor
    clock = [1000.0]
    seen = []
    def restart(p):
        seen.append(mon.snapshot())              # would deadlock if the lock were held
        clock[0] += 50                           # a slow restart
    mon = Monitor(lambda _p: {"services": _svc(web="unhealthy", db="unhealthy")}, restart,
                  start_grace=0, unhealthy_checks=1, clock=lambda: clock[0])
    assert mon.check() == ["web", "db"]
    assert seen[1]["restarts_in_window"] == {"web": 1, "db": 1}
    assert mon._restarts["web"] == [1000.0] and mon._restarts["db"] == [1050.0]  # own timestamps


def test_monitor_rereads_state_after_a_slow_restart():
    from emonos_supervisor.monitor import Monitor
    state = {"services": _svc(web="unhealthy", db="unhealthy")}
    restarts = []
    def restart(p):
        restarts.append(p["service"])
        state["services"] = _svc()               # db recovered while web was restarting
    mon = Monitor(lambda _p: state, restart, start_grace=0, unhealthy_checks=1)
    assert mon.check() == ["web"] and restarts == ["web"]


def test_monitor_does_not_restart_a_service_stopped_during_a_restart():
    from emonos_supervisor.monitor import Monitor
    state = {"services": _svc(web="unhealthy", db="unhealthy")}
    restarts = []
    def restart(p):
        restarts.append(p["service"])
        state["services"] = _svc(web="healthy")
        state["services"]["db"] = {"state": "exited", "health": "none"}
    mon = Monitor(lambda _p: state, restart, start_grace=0, unhealthy_checks=1)
    mon.check()
    assert restarts == ["web"]


def test_monitor_rereads_state_after_a_failed_restart_too():
    from emonos_supervisor.monitor import Monitor
    state = {"services": _svc(web="unhealthy", db="unhealthy")}
    restarts = []
    def restart(p):
        restarts.append(p["service"])
        state["services"] = _svc()               # db recovered while web's restart ran...
        raise RuntimeError("restart of web failed")   # ...and web's restart then failed
    mon = Monitor(lambda _p: state, restart, start_grace=0, unhealthy_checks=1)
    assert mon.check() == []
    assert restarts == ["web"]                   # db was not restarted from a stale snapshot


def test_monitor_flags_a_failed_service_that_is_not_running_but_does_not_restart_it():
    clock = [1000.0]
    down = _svc()
    down["db"] = {"state": "exited", "health": "none"}
    mon, restarts, state = _monitor(down, clock, unhealthy_checks=3)
    for _ in range(2):
        mon.check()
    assert mon.snapshot()["flagged"] == {}
    mon.check()
    assert list(mon.snapshot()["flagged"]) == ["db"] and restarts == []
    state["services"] = _svc()
    mon.check()
    assert mon.snapshot()["flagged"] == {}
def _peer_server(tmp_path, uids, session_check=None):
    import os
    reg = Registry()
    reg.register("look")(lambda p: {"ok": True})
    reg.register("change", kind="write")(lambda p: {"changed": True})
    server = Server(str(tmp_path / "p.sock"), reg, "secret", peer_uids=uids, session_check=session_check)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, os.getuid()


def test_listed_peer_uid_may_read_without_a_token(tmp_path, caplog):
    import os
    server, me = _peer_server(tmp_path, [os.getuid()])
    try:
        with caplog.at_level(logging.INFO, logger="emonos.supervisor.audit"):
            assert call(server.server_address, "GET", "/v1/operations", token=None)[0] == 200
            status, body = call(server.server_address, "POST", "/v1/operations/look", {}, token=None)
        assert (status, body) == (200, {"result": {"ok": True}})
        assert "by=peer" in caplog.text
    finally:
        server.shutdown(); server.server_close()


def test_listed_peer_uid_cannot_write_or_use_a_wrong_token(tmp_path):
    import os
    server, _ = _peer_server(tmp_path, [os.getuid()])
    try:
        assert call(server.server_address, "POST", "/v1/operations/change", {}, token=None)[0] == 403
        assert call(server.server_address, "POST", "/v1/operations/change", {})[0] == 200  # real token
        # A presented-but-wrong token never falls back to the peer identity.
        assert call(server.server_address, "POST", "/v1/operations/look", {}, token="wrong")[0] == 401
    finally:
        server.shutdown(); server.server_close()


def test_unlisted_peer_uid_is_unauthorised(tmp_path):
    import os
    server, _ = _peer_server(tmp_path, [os.getuid() + 1])
    try:
        assert call(server.server_address, "POST", "/v1/operations/look", {}, token=None)[0] == 401
        assert call(server.server_address, "GET", "/v1/operations", token=None)[0] == 401
    finally:
        server.shutdown(); server.server_close()


def test_no_peer_uids_means_token_only(api):
    assert call(api, "POST", "/v1/operations/boom", {}, token=None)[0] == 401


def test_monitor_down_and_unhealthy_streaks_are_separate():
    clock = [1000.0]
    mon, restarts, state = _monitor(_svc(), clock, unhealthy_checks=3)
    down = _svc(); down["web"] = {"state": "exited", "health": "none"}
    bad = _svc(web="unhealthy")
    for observed in (down, down, bad):           # 2 down then 1 unhealthy: no streak reached 3
        state["services"] = observed
        mon.check()
    assert restarts == [] and mon.snapshot()["flagged"] == {}
    for observed in (bad, bad, down):            # unhealthy x2 then 1 down: nothing flagged yet
        state["services"] = observed
        mon.check()
    assert mon.snapshot()["flagged"] == {}


def test_monitor_not_running_flag_does_not_block_a_later_unhealthy_restart():
    clock = [1000.0]
    down = _svc(); down["db"] = {"state": "exited", "health": "none"}
    mon, restarts, state = _monitor(down, clock, unhealthy_checks=2)
    mon.check(); mon.check()
    assert "db" in mon.snapshot()["flagged"]
    state["services"] = _svc(db="unhealthy")     # started again, but unhealthy
    mon.check(); mon.check()
    assert restarts == ["db"] and "db" not in mon.snapshot()["flagged"]


def _post_with_cookie(sock, path, cookie):
    conn = UnixConn(sock)
    headers = {"Content-Type": "application/json"}
    if cookie:
        headers["X-Emoncms-Cookie"] = cookie
    conn.request("POST", path, body="{}", headers=headers)
    response = conn.getresponse()
    return response.status, json.loads(response.read())


def test_peer_write_needs_an_admin_session(tmp_path, caplog):
    import os
    server, _ = _peer_server(tmp_path, [os.getuid()], session_check=lambda c: c == "admin-cookie")
    try:
        with caplog.at_level(logging.INFO, logger="emonos.supervisor.audit"):
            assert _post_with_cookie(server.server_address, "/v1/operations/change", "admin-cookie")[0] == 200
            assert "by=session" in caplog.text
        assert _post_with_cookie(server.server_address, "/v1/operations/change", "user-cookie")[0] == 403
        assert _post_with_cookie(server.server_address, "/v1/operations/change", None)[0] == 403
    finally:
        server.shutdown(); server.server_close()


def test_session_check_errors_deny(tmp_path):
    import os
    def boom(_cookie):
        raise OSError("emoncms down")
    server, _ = _peer_server(tmp_path, [os.getuid()], session_check=boom)
    try:
        assert _post_with_cookie(server.server_address, "/v1/operations/change", "x")[0] == 403
    finally:
        server.shutdown(); server.server_close()
