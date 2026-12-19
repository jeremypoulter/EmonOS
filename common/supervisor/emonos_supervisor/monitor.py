"""Ongoing health monitor for the application stack (issue #16).

Policy (agreed with the maintainer): when a service stays unhealthy, restart
it a few times, then stop and flag the problem. The monitor only ever calls
``app.restart``. It never changes OS slots, never rolls back and never
reboots: from a committed slot that decision is left to a person.
"""

import logging
import threading
import time

LOG = logging.getLogger("emonos.supervisor.monitor")

# The monitor of this process, for the app.monitor operation to report.
current = None


class Monitor:
    def __init__(self, status, restart, interval=30.0, unhealthy_checks=3,
                 max_restarts=3, window=3600.0, start_grace=300.0, clock=time.monotonic):
        self._status, self._restart = status, restart
        self.interval, self.unhealthy_checks = interval, unhealthy_checks
        self.max_restarts, self.window, self.start_grace = max_restarts, window, start_grace
        self._clock = clock
        self._started = clock()
        self._bad = {}        # service -> consecutive running-but-unhealthy checks
        self._down = {}       # service -> consecutive not-running checks (separate streak)
        self._flag_is_down = {}  # service -> True if its flag is a "not running" one
        self._restarts = {}   # service -> monotonic times of recent restarts
        self._flagged = {}    # service -> reason, until it recovers
        self._lock = threading.Lock()
        self._last_ok = None

    def check(self):
        """Run one check; returns the services restarted by it."""
        try:
            services = self._status({})["services"]
        except Exception as exc:  # docker itself is down: nothing to act on
            LOG.warning("app status unavailable: %s", exc)
            return []
        restarted = []
        restart_attempted = False
        for name, info in services.items():
            if restart_attempted:
                # An earlier restart can take up to 120 s: read this service's state again.
                try:
                    info = self._status({})["services"][name]
                except Exception as exc:
                    LOG.warning("app status unavailable: %s", exc)
                    continue
            if self._decide(name, info):
                # The restart runs outside the lock so app.monitor never waits on docker.
                restart_attempted = True  # a failed restart can also take a long time
                try:
                    self._restart({"service": name})
                    restarted.append(name)
                except Exception as exc:
                    LOG.error("restart of %s failed: %s", name, exc)
        with self._lock:
            self._last_ok = self._clock()
        return restarted

    def _decide(self, name, info):
        """Update counters for one service; True if it should be restarted now."""
        with self._lock:
            now = self._clock()
            running = info["state"] == "running"
            if running:
                self._down[name] = 0
                if self._flag_is_down.pop(name, False):
                    # Running again: a "not running" flag no longer describes it, and must
                    # not block restarts if it now turns out to be unhealthy.
                    self._flagged.pop(name, None)
            else:
                self._bad[name] = 0
            if running and info["health"] in ("healthy", "none"):
                self._bad[name] = 0
                if self._flagged.pop(name, None):
                    LOG.info("%s recovered", name)
                return False
            if now - self._started < self.start_grace or (running and info["health"] != "unhealthy"):
                self._bad[name] = 0  # in grace, or "starting": neither good nor bad, keeps any flag
                self._down[name] = 0
                return False
            if not running:
                # Never restart a stopped container: that could undo a deliberate stop, and
                # Docker's restart policy already covers crashes. Flag it for attention instead.
                self._down[name] = self._down.get(name, 0) + 1
                if self._down[name] >= self.unhealthy_checks and name not in self._flagged:
                    self._flagged[name] = f"not running ({info['state']}); not restarted automatically"
                    self._flag_is_down[name] = True
                    LOG.error("%s %s", name, self._flagged[name])
                return False
            self._bad[name] = self._bad.get(name, 0) + 1
            if self._bad[name] < self.unhealthy_checks or name in self._flagged:
                return False
            recent = [t for t in self._restarts.get(name, []) if now - t < self.window]
            if len(recent) >= self.max_restarts:
                self._restarts[name] = recent
                self._flagged[name] = f"still unhealthy after {len(recent)} restarts"
                self._flag_is_down[name] = False
                LOG.error("%s %s; giving up, needs attention", name, self._flagged[name])
                return False
            recent.append(now)  # reserve the attempt before the (slow) restart runs
            self._restarts[name] = recent
            self._bad[name] = 0
            LOG.warning("%s unhealthy for %d checks; restarting", name, self.unhealthy_checks)
            return True

    def snapshot(self):
        with self._lock:
            return {"running": True, "flagged": dict(self._flagged),
                    "restarts_in_window": {n: len([t for t in ts if self._clock() - t < self.window])
                                           for n, ts in self._restarts.items()}}

    def run(self, stop):
        while not stop.wait(self.interval):
            self.check()
