"""Built-in operations. Later slices add RAUC, power and app-stack operations."""

import os
import platform

from . import __version__
from .registry import Registry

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
