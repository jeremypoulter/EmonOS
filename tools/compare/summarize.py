#!/usr/bin/env python3
import csv, json, re, statistics
from pathlib import Path

import os
ROOT = Path(os.environ["EMONOS_COMPARE_DIR"])
TARGETS = ["pi4-buildroot", "pi4-debian", "x86-buildroot", "x86-debian"]
rows = []


def add(t, group, metric, value, unit=""):
    rows.append([t, group, metric, value, unit])


def section(text, name):
    m = re.search(rf"=== {name}\n(.*?)(?=\n=== |\Z)", text, re.S)
    return m.group(1) if m else ""


def parse_idle(t, tag):
    p = ROOT / t / f"{tag}.txt"
    if not p.exists():
        return
    x = p.read_text()
    g = f"idle:{tag}"
    s, e = section(x, "window_start"), section(x, "window_end")

    def cpu(blk):
        v = list(map(int, re.search(r"^cpu\s+(.*)$", blk, re.M).group(1).split()))
        return sum(v[:8]), v[3] + v[4]  # total, idle+iowait

    def disk(blk):
        return int(re.search(r"^disk \d+ \d+ \d+ (\d+)", blk, re.M).group(1))

    def up(blk):
        return float(re.findall(r"^(\d+\.\d+)$", blk, re.M)[0])

    def ctxt(blk):
        return int(re.search(r"^ctxt (\d+)", blk, re.M).group(1))

    def procs(blk):
        return int(re.search(r"^processes (\d+)", blk, re.M).group(1))
    t0, i0 = cpu(s)
    t1, i1 = cpu(e)
    dt = up(e) - up(s)
    add(t, g, "window_seconds", round(dt, 1), "s")
    add(t, g, "cpu_idle_pct", round(100 * (i1 - i0) / (t1 - t0), 2), "%")
    add(t, g, "cpu_busy_pct_of_all_cpus", round(100 * (1 - (i1 - i0) / (t1 - t0)), 2), "%")
    add(t, g, "disk_write_kB_per_s", round((disk(e) - disk(s)) * 512 / 1024 / dt, 2), "kB/s")
    add(t, g, "context_switches_per_s", round((ctxt(e) - ctxt(s)) / dt), "/s")
    add(t, g, "forks_per_s", round((procs(e) - procs(s)) / dt, 2), "/s")
    mem = section(x, "meminfo")
    kv = {k: int(v) for k, v in re.findall(r"^(\w+):\s+(\d+) kB", mem, re.M)}
    add(t, g, "MemTotal", kv["MemTotal"] // 1024, "MiB")
    add(t, g, "MemAvailable", kv["MemAvailable"] // 1024, "MiB")
    add(t, g, "mem_used_(total-available)", (kv["MemTotal"] - kv["MemAvailable"]) // 1024, "MiB")
    add(t, g, "MemFree", kv["MemFree"] // 1024, "MiB")
    add(t, g, "page_cache_Cached", kv["Cached"] // 1024, "MiB")
    add(t, g, "AnonPages", kv["AnonPages"] // 1024, "MiB")
    add(t, g, "Slab", kv["Slab"] // 1024, "MiB")
    add(t, g, "loadavg_1_5_15", " ".join(section(x, "loadavg").split()[:3]))
    add(t, g, "processes_total_incl_kthreads", section(x, "process_count").strip())
    add(t, g, "processes_userspace", section(x, "userspace_process_count").strip())
    add(t, g, "threads", section(x, "thread_count").strip())
    svc = [l for l in section(x, "services_running").splitlines() if l.strip()]
    add(t, g, "running_services", len(svc))
    ps = [l.split(None, 3) for l in section(x, "processes_kb_pss_rss_name").splitlines() if l.strip()]
    ps = [p for p in ps if "collect.sh" not in (p[3] if len(p) > 3 else "") and not (len(p) > 3 and p[3].startswith("sort"))]
    add(t, g, "sum_userspace_PSS", sum(int(p[0]) for p in ps) // 1024, "MiB")
    for i, p in enumerate(ps[:6]):
        add(t, g, f"top_process_{i + 1}_PSS_MiB", f"{int(p[0]) / 1024:.1f}", (p[3] if len(p) > 3 else "")[:40].strip())
    for l in section(x, "docker_stats").splitlines():
        m = re.match(r"(\S+) cpu=(\S+) mem=(\S+)", l)
        if m:
            add(t, g, f"docker_{m.group(1)}", f"cpu {m.group(2)} mem {m.group(3)}")
    cg = {}
    for l in section(x, "cgroup_memory").splitlines():
        m = re.match(r"(\d+) (\S+)", l)
        if m:
            cg[m.group(2)] = int(m.group(1))
    if "system.slice" in cg:
        add(t, g, "cgroup_system.slice_memory", cg["system.slice"] // 1048576, "MiB")
    if tag == "idle-stack":
        for k, label in (("docker", "docker --version"), ("kernel", "Linux "), ):
            pass
        ver = section(x, "versions")
        add(t, g, "kernel", re.search(r"Linux \S+ (\S+)", ver).group(1))
        add(t, g, "docker", re.search(r"^docker (\S+)", ver, re.M).group(1))
        add(t, g, "containerd", re.search(r"containerd \S+ (\S+)", ver).group(1))
        add(t, g, "systemd", re.search(r"systemd (\d+)", ver).group(1))
        add(t, g, "rauc", re.search(r"rauc (\S+)", ver).group(1))
        add(t, g, "modules_loaded", section(x, "modules").strip())
        for l in section(x, "df").splitlines():
            parts = l.split()
            if len(parts) >= 6 and parts[-1] in ("/", "/mnt/data"):
                add(t, "disk", f"df {parts[-1]} size/used/avail", f"{int(parts[1]) >> 20}/{int(parts[2]) >> 20}/{int(parts[3]) >> 20}", "MiB")
        sa = section(x, "systemd_analyze").strip()
        if "Startup finished" in sa:
            add(t, "boot", "systemd-analyze", sa.replace("\n", " "))
        add(t, "disk", "du_-xs_/", section(x, "rootfs_du").split()[0], "kB")


for t in TARGETS:
    p = ROOT / t / "timings.json"
    if p.exists():
        data = json.loads(p.read_text())
        for r in data:
            for k, name in (("login_s", "login"), ("http200_s", "http200"), ("health_commit_seen_s", "health_commit_seen")):
                add(t, "boot", f"{r['label']}_{name}", r[k], "s")
        normal = [r for r in data if r["label"].startswith("normal")]
        for k, name in (("login_s", "login"), ("http200_s", "http200"), ("health_commit_seen_s", "health_commit_seen")):
            vals = [r[k] for r in normal if r[k] is not None]
            if vals:
                add(t, "boot", f"normal_median_{name}", statistics.median(vals), "s")
        for r in data:
            u = r["units_monotonic"]
            if r["label"] == "first" or r["label"] == "normal1":
                for unit in ("emonos-preload", "emonos-app", "emonos-health"):
                    if unit in u:
                        add(t, "boot", f"{r['label']}_{unit}_active_at_(kernel_monotonic)", u[unit]["active_s"], "s")
    for tag in ("idle-stack", "idle-no-stack", "idle-no-docker"):
        parse_idle(t, tag)
    p = ROOT / t / "update.json"
    if p.exists():
        u = json.loads(p.read_text())
        for k, v in u.items():
            if isinstance(v, (int, float)):
                add(t, "update", k, v, "s" if k.endswith("_s") else "bytes")
    p = ROOT / t / "image-facts.txt"
    if p.exists():
        for l in p.read_text().splitlines():
            m = re.match(r"(\w+_bytes) (\d+)", l)
            if m:
                add(t, "image", m.group(1), m.group(2), "bytes")
            m = re.match(r"Filesystem size (\d+) bytes", l)
            if m:
                add(t, "image", "rootfs_squashfs_bytes", m.group(1), "bytes")

with open(ROOT / "summary.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["target", "group", "metric", "value", "unit"])
    w.writerows(rows)
print(len(rows), "rows")
