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
        self._bad = {}        # service -> consecutive unhealthy checks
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
        now = self._clock()
        restarted = []
        with self._lock:
            self._last_ok = now
            for name, info in services.items():
                bad = info["state"] != "running" or info["health"] == "unhealthy"
                if not bad or now - self._started < self.start_grace:
                    if not bad:
                        self._bad[name] = 0
                        if self._flagged.pop(name, None):
                            LOG.info("%s recovered", name)
                    continue
                self._bad[name] = self._bad.get(name, 0) + 1
                if self._bad[name] < self.unhealthy_checks or name in self._flagged:
                    continue
                recent = [t for t in self._restarts.get(name, []) if now - t < self.window]
                self._restarts[name] = recent
                if len(recent) >= self.max_restarts:
                    self._flagged[name] = f"still unhealthy after {len(recent)} restarts"
                    LOG.error("%s %s; giving up, needs attention", name, self._flagged[name])
                    continue
                LOG.warning("%s unhealthy for %d checks; restarting", name, self._bad[name])
                try:
                    self._restart({"service": name})
                    restarted.append(name)
                except Exception as exc:
                    LOG.error("restart of %s failed: %s", name, exc)
                recent.append(now)
                self._bad[name] = 0
        return restarted

    def snapshot(self):
        with self._lock:
            return {"running": True, "flagged": dict(self._flagged),
                    "restarts_in_window": {n: len([t for t in ts if self._clock() - t < self.window])
                                           for n, ts in self._restarts.items()}}

    def run(self, stop):
        while not stop.wait(self.interval):
            self.check()
