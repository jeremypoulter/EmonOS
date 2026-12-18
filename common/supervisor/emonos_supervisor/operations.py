"""Built-in operations. Every external command here has a fixed argv: callers
choose an operation, never a command line."""

import json
import platform
import re
import subprocess
import threading

from . import __version__
from .registry import InvalidParams, Registry

registry = Registry()


def _os_release():
    info = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(path) as handle:
                for line in handle:
                    key, sep, value = line.strip().partition("=")
                    if sep:
                        info[key] = value.strip('"')
            break
        except OSError:
            continue
    return info


@registry.register("info")
def info(_params):
    """Host and supervisor identity."""
    release = _os_release()
    return {
        "supervisor": __version__,
        "hostname": platform.node(),
        "machine": platform.machine(),
        "kernel": platform.release(),
        "os": release.get("PRETTY_NAME", ""),
        "os_version": release.get("VERSION_ID", ""),
        "uptime_s": _uptime(),
    }


def _uptime():
    try:
        with open("/proc/uptime") as handle:
            return float(handle.read().split()[0])
    except (OSError, ValueError):
        return None


# Units the API may report on; callers cannot ask about arbitrary units.
SERVICES = (
    "docker.service",
    "emonos-app.service",
    "emonos-health.service",
    "emonos-supervisor.service",
    "rauc.service",
)
POWER_DELAY_S = 2.0  # let the HTTP response reach the caller before the system goes down


def run_command(argv, timeout=15):
    """The single place a subprocess starts. Tests replace it."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


@registry.register("rauc.status")
def rauc_status(_params):
    """Booted slot and the state of every RAUC slot."""
    result = run_command(["rauc", "status", "--output-format=json"])
    if result.returncode != 0:
        raise RuntimeError("rauc status failed")
    status = json.loads(result.stdout)
    return {
        "compatible": status.get("compatible"),
        "booted": status.get("booted"),
        "boot_primary": status.get("boot_primary"),
        "slots": status.get("slots", []),
    }


@registry.register("services.status")
def services_status(_params):
    """ActiveState of the fixed set of EmonOS services."""
    states = {}
    for unit in SERVICES:
        result = run_command(["systemctl", "is-active", unit])
        # is-active exits non-zero for anything but "active" but still prints the state.
        states[unit] = result.stdout.strip() or "unknown"
    return {"services": states}


def _power(verb):
    # Delay so the caller gets its 200 before the host goes away.
    timer = threading.Timer(POWER_DELAY_S, lambda: run_command(["systemctl", verb]))
    timer.daemon = True
    timer.start()
    return {"action": verb, "in_s": POWER_DELAY_S}


@registry.register("system.reboot", kind="write")
def system_reboot(_params):
    """Reboot the host after a short delay."""
    return _power("reboot")


@registry.register("system.shutdown", kind="write")
def system_shutdown(_params):
    """Power the host off after a short delay."""
    return _power("poweroff")


# The application stack's compose project and the services callers may name.
APP_PROJECT = "emonos"
APP_SERVICES = ("web", "db", "redis", "mqtt")
_COMPOSE_FILTERS = (
    "--filter", f"label=com.docker.compose.project={APP_PROJECT}",
)
_HEALTH = re.compile(r"\((healthy|unhealthy|health: starting)\)")


@registry.register("app.status")
def app_status(_params):
    """State and health of each application container."""
    result = run_command(["docker", "ps", "-a", *_COMPOSE_FILTERS, "--format",
                          '{{.Label "com.docker.compose.service"}}\t{{.State}}\t{{.Status}}'])
    if result.returncode != 0:
        raise RuntimeError("docker ps failed")
    found = {}
    for line in result.stdout.splitlines():
        service, _, rest = line.partition("\t")
        state, _, status = rest.partition("\t")
        if service not in APP_SERVICES:
            continue
        match = _HEALTH.search(status)
        found[service] = {"state": state,
                          "health": ("starting" if match and "starting" in match.group(1)
                                     else match.group(1)) if match else "none"}
    services = {name: found.get(name, {"state": "missing", "health": "none"}) for name in APP_SERVICES}
    healthy = all(s["state"] == "running" and s["health"] in ("healthy", "none") for s in services.values())
    return {"healthy": healthy, "services": services}


@registry.register("app.restart", kind="write")
def app_restart(params):
    """Restart one application container. Data on the data partition is not touched."""
    service = params.get("service")
    if service not in APP_SERVICES:
        raise InvalidParams(f"service must be one of {', '.join(APP_SERVICES)}")
    # Running containers only: restarting a stopped one would start it and undo a deliberate stop.
    found = run_command(["docker", "ps", "-q", "--filter", "status=running", *_COMPOSE_FILTERS,
                         "--filter", f"label=com.docker.compose.service={service}"])
    ids = found.stdout.split()
    if found.returncode != 0 or len(ids) != 1:
        raise RuntimeError(f"{service} is not a single running container")
    # A bounded stop time: the database gets longer to flush than the others.
    grace = "90" if service == "db" else "10"
    result = run_command(["docker", "restart", "--time", grace, ids[0]], timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"restart of {service} failed")
    return {"restarted": service}


@registry.register("app.monitor")
def app_monitor(_params):
    """Services the health monitor has given up on, and its recent restarts."""
    from . import monitor
    return monitor.current.snapshot() if monitor.current else {"running": False}
