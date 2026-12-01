#!/usr/bin/env python3
"""Issue #103 probe: sample the host side of a running QEMU guest.

Every 0.25 s it records the scheduler state and wait channel of every QEMU
and strace thread. Every 5 s it writes one JSON line with host CPU split,
per-thread CPU/guest time, run-queue delay, context switches and the state
histogram. Every 15 s it snapshots KVM tracepoint histograms (cumulative).

Run as root (tracefs). Usage: host-sampler.py OUTDIR
"""

import json
import os
import signal
import sys
import time

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
TRACE = "/sys/kernel/tracing"
HISTS = {
    "kvm_exit": "hist:keys=exit_reason:sort=hitcount.descending:size=256",
    "kvm_userspace_exit": "hist:keys=reason:sort=hitcount.descending",
    "kvm_pio": "hist:keys=port,rw:sort=hitcount.descending:size=256",
    "kvm_mmio": "hist:keys=gpa,type:sort=hitcount.descending:size=1024",
    "kvm_msr": "hist:keys=ecx,write:sort=hitcount.descending:size=256",
    "kvm_hypercall": "hist:keys=nr:sort=hitcount.descending",
    "kvm_apic_ipi": "hist:keys=dest_id:sort=hitcount.descending",
    "kvm_inj_virq": "hist:keys=irq:sort=hitcount.descending:size=256",
    "kvm_set_irq": "hist:keys=gsi,level:sort=hitcount.descending",
    "kvm_vcpu_wakeup": "hist:keys=waited,valid:vals=hitcount,ns:sort=hitcount.descending",
}


def setup_hists():
    for event, trigger in HISTS.items():
        path = f"{TRACE}/events/kvm/{event}/trigger"
        try:
            with open(path, "w") as handle:
                handle.write(trigger)
        except OSError as error:
            print(f"hist {event}: {error}", file=sys.stderr)


def clear_hists(*_):
    dump_hists(time.time())
    for event, trigger in HISTS.items():
        try:
            with open(f"{TRACE}/events/kvm/{event}/trigger", "w") as handle:
                handle.write("!" + trigger)
        except OSError:
            pass
    raise SystemExit(0)


def dump_hists(stamp):
    with open(f"{OUT}/kvm-hist.txt", "a") as out:
        out.write(f"##### {stamp:.1f}\n")
        for event in HISTS:
            try:
                with open(f"{TRACE}/events/kvm/{event}/hist") as handle:
                    lines = [line for line in handle if line.strip() and not line.startswith("#")]
            except OSError:
                continue
            out.write(f"### {event}\n")
            out.writelines(lines[:60])


def read(path):
    try:
        with open(path) as handle:
            return handle.read()
    except OSError:
        return ""


def find_pids():
    qemu = strace = None
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        comm = read(f"/proc/{entry}/comm").strip()
        if comm.startswith("qemu-system"):
            qemu = int(entry)
        elif comm == "strace":
            strace = int(entry)
    return qemu, strace


def threads(pid):
    try:
        return [int(tid) for tid in os.listdir(f"/proc/{pid}/task")]
    except OSError:
        return []


def task_stat(pid, tid):
    raw = read(f"/proc/{pid}/task/{tid}/stat")
    if not raw:
        return None
    comm = raw[raw.index("(") + 1:raw.rindex(")")]
    fields = raw[raw.rindex(")") + 2:].split()
    # fields[0] is field 3 (state); utime=14, stime=15, guest_time=43
    return {
        "comm": comm,
        "state": fields[0],
        "utime": int(fields[11]),
        "stime": int(fields[12]),
        "guest": int(fields[40]) if len(fields) > 40 else 0,
        "cpu": int(fields[36]) if len(fields) > 36 else -1,
    }


def schedstat(pid, tid):
    parts = read(f"/proc/{pid}/task/{tid}/schedstat").split()
    return (int(parts[0]), int(parts[1])) if len(parts) >= 2 else (0, 0)


def ctxt(pid, tid):
    vol = invol = 0
    for line in read(f"/proc/{pid}/task/{tid}/status").splitlines():
        if line.startswith("voluntary_ctxt_switches"):
            vol = int(line.split()[1])
        elif line.startswith("nonvoluntary_ctxt_switches"):
            invol = int(line.split()[1])
    return vol, invol


def cpu_totals():
    for line in read("/proc/stat").splitlines():
        if line.startswith("cpu "):
            return [int(x) for x in line.split()[1:]]
    return []


def main():
    signal.signal(signal.SIGTERM, clear_hists)
    signal.signal(signal.SIGINT, clear_hists)
    setup_hists()
    log = open(f"{OUT}/host-threads.jsonl", "a", buffering=1)
    pid = strace = None
    states = {}
    last = {}
    last_cpu = cpu_totals()
    next_emit = time.monotonic() + 5
    next_hist = time.monotonic() + 15
    while True:
        now = time.monotonic()
        if pid is None or not os.path.exists(f"/proc/{pid}"):
            pid, strace = find_pids()
            last = {}
            states = {}
        procs = [p for p in (pid, strace) if p]
        for proc in procs:
            for tid in threads(proc):
                stat = task_stat(proc, tid)
                if not stat:
                    continue
                key = f"{proc}:{tid}:{stat['comm']}"
                wchan = read(f"/proc/{proc}/task/{tid}/wchan").strip() or "-"
                label = stat["state"] if stat["state"] == "R" else f"{stat['state']}:{wchan}"
                bucket = states.setdefault(key, {})
                bucket[label] = bucket.get(label, 0) + 1
        if now >= next_emit:
            record = {"t": time.time(), "qemu": pid, "strace": strace, "threads": {}}
            cpu = cpu_totals()
            if cpu and last_cpu:
                delta = [a - b for a, b in zip(cpu, last_cpu)]
                names = ["user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal", "guest", "guest_nice"]
                record["host_cpu"] = dict(zip(names, delta))
            last_cpu = cpu
            for proc in procs:
                for tid in threads(proc):
                    stat = task_stat(proc, tid)
                    if not stat:
                        continue
                    key = f"{proc}:{tid}:{stat['comm']}"
                    run_ns, wait_ns = schedstat(proc, tid)
                    vol, invol = ctxt(proc, tid)
                    current = (stat["utime"], stat["stime"], stat["guest"], run_ns, wait_ns, vol, invol)
                    previous = last.get(key)
                    last[key] = current
                    if previous is None:
                        continue
                    d = [a - b for a, b in zip(current, previous)]
                    if not any(d) and stat["comm"] == "worker":
                        continue
                    record["threads"][key] = {
                        "ut": d[0], "st": d[1], "gt": d[2],
                        "run_ms": d[3] // 1_000_000, "wait_ms": d[4] // 1_000_000,
                        "vcs": d[5], "ivcs": d[6], "states": states.get(key, {}),
                    }
            states = {}
            log.write(json.dumps(record) + "\n")
            next_emit = now + 5
        if now >= next_hist:
            dump_hists(time.time())
            next_hist = now + 15
        time.sleep(0.25)


if __name__ == "__main__":
    main()
