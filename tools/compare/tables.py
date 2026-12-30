#!/usr/bin/env python3
import csv, re, json
from pathlib import Path
import os, sys
# usage: tables.py [<previous compare dir>]; the current one is EMONOS_COMPARE_DIR
NEW = Path(os.environ["EMONOS_COMPARE_DIR"])
OLD = Path(sys.argv[1]) if len(sys.argv) > 1 else NEW
T = ["pi4-buildroot", "pi4-debian", "x86-buildroot", "x86-debian"]
HEAD = ["Pi BR", "Pi Deb", "x86 BR", "x86 Deb"]

def load(d):
    m = {}
    for r in list(csv.reader(open(d / "summary.csv")))[1:]:
        m[(r[0], r[1], r[2])] = r[3]   # later duplicate wins
    po = {}
    for t in T:
        p = d / t / "run.log"
        po[t] = [float(x) for x in re.findall(r"poweroff took ([\d.]+)", p.read_text())] if p.exists() else []
    return m, po

def get(m, t, g, k):
    v = m.get((t, g, k))
    try: return float(v)
    except (TypeError, ValueError): return None

def metrics(m, po):
    o = {}
    for t in T:
        r = {}
        for k in ("artifact_zip_bytes", "raucb_bytes", "rootfs_squashfs_bytes", "rootfs_used_uncompressed_bytes", "img_zstd3_bytes", "img_apparent_bytes"):
            r[k] = get(m, t, "image", k)
        for k in ("first_login", "first_http200", "first_health_commit_seen", "normal_median_login", "normal_median_http200", "normal_median_health_commit_seen"):
            r[k] = get(m, t, "boot", k)
        r["poweroff"] = (min(po[t]), max(po[t])) if po[t] else None
        g = "idle:idle-stack"
        for k, n in (("cpu_busy_pct_of_all_cpus", "cpu"), ("context_switches_per_s", "ctxt"), ("disk_write_kB_per_s", "wr"), ("mem_used_(total-available)", "mem"), ("sum_userspace_PSS", "pss"), ("cgroup_system.slice_memory", "cg"), ("processes_userspace", "pu"), ("running_services", "svc"), ("modules_loaded", "mod"), ("MemTotal", "tot")):
            r[n] = get(m, t, g, k)
        r["mem_nostack"] = get(m, t, "idle:idle-no-stack", "mem_used_(total-available)")
        r["mem_nodocker"] = get(m, t, "idle:idle-no-docker", "mem_used_(total-available)")
        r["kernel"] = m.get((t, g, "kernel")); r["docker"] = m.get((t, g, "docker")); r["containerd"] = m.get((t, g, "containerd"))
        r["systemd"] = m.get((t, g, "systemd")); r["rauc"] = m.get((t, g, "rauc"))
        for k in ("install_s", "update_login_s", "update_commit_seen_s", "update_http200_s", "install_broken_s", "rollback_trial_login_s", "rollback_health_reboot_s", "rollback_good_login_s", "rollback_good_commit_seen_s"):
            r[k] = get(m, t, "update", k)
        o[t] = r
    return o

def f(v, nd=1, mb=False):
    if v is None: return "n/a"
    if isinstance(v, tuple): return f"{v[0]:.1f}-{v[1]:.1f}"
    if mb: return f"{v / 1e6:.0f} MB" if v < 1e9 else f"{v / 1e9:.2f} GB"
    return f"{v:.{nd}f}".rstrip("0").rstrip(".") if nd else f"{v:.0f}"

def row(label, new, old, key, nd=1, mb=False, delta=True):
    cells = []
    for t in T:
        a, b = new[t][key], old[t][key]
        c = f(a, nd, mb)
        if delta and isinstance(a, float) and isinstance(b, float) and abs(a - b) > 1e-9 and not mb:
            c += f" ({a - b:+.{nd}f})"
        elif delta and isinstance(a, float) and isinstance(b, float) and mb and abs(a - b) > 1e6:
            c += f" ({(a - b) / 1e6:+.0f} MB)"
        cells.append(c)
    return f"| {label} | " + " | ".join(cells) + " |"

mn, pn = load(NEW); mo, po = load(OLD)
new, old = metrics(mn, pn), metrics(mo, po)
out = []
hdr = "| | " + " | ".join(HEAD) + " |\n|---|---|---|---|---|"
out += ["### Image sizes (delta vs previous run in brackets)", hdr]
for lab, k in (("CI artifact zip", "artifact_zip_bytes"), (".raucb bundle", "raucb_bytes"), ("Rootfs squashfs", "rootfs_squashfs_bytes"), ("Rootfs used uncompressed", "rootfs_used_uncompressed_bytes"), (".img zstd -3 (Pi Deb: CI .zst)", "img_zstd3_bytes")):
    out.append(row(lab, new, old, k, 0, True))
out += ["", "### Boot, seconds from power-on (delta vs previous run)", hdr]
for lab, k in (("First boot: login", "first_login"), ("First boot: HTTP 200", "first_http200"), ("First boot: health committed", "first_health_commit_seen"), ("Normal login (median of 3)", "normal_median_login"), ("Normal HTTP 200 (median)", "normal_median_http200"), ("Normal health committed (median)", "normal_median_health_commit_seen")):
    out.append(row(lab, new, old, k))
out.append("| Clean poweroff (range) | " + " | ".join(f(new[t]["poweroff"]) for t in T) + " |")
out += ["", "### Idle (stack running, 60 s window 5 min after healthy; delta vs previous run)", hdr]
for lab, k, nd in (("CPU busy % (all cores)", "cpu", 2), ("Context switches/s", "ctxt", 0), ("Disk writes kB/s", "wr", 1), ("Memory used MiB (total-available)", "mem", 0), ("Userspace PSS sum MiB", "pss", 0), ("Cgroup system.slice MiB", "cg", 0), ("Userspace processes", "pu", 0), ("Running services", "svc", 0), ("Modules loaded", "mod", 0), ("Stack stopped: memory used MiB", "mem_nostack", 0), ("Stack + Docker stopped: memory used MiB", "mem_nodocker", 0)):
    out.append(row(lab, new, old, k, nd))
out.append("| Kernel | " + " | ".join(str(new[t]["kernel"]) for t in T) + " |")
out.append("| Docker / containerd | " + " | ".join(f"{new[t]['docker']} / {new[t]['containerd']}" for t in T) + " |")
out.append("| systemd / RAUC | " + " | ".join(f"{new[t]['systemd']} / {new[t]['rauc']}" for t in T) + " |")
out += ["", "### Pi update and rollback, seconds (delta vs previous run)", "| | Pi BR | Pi Deb |", "|---|---|---|"]
for lab, k in (("`rauc install` (0.1.0 own bundle)", "install_s"), ("Reboot to login", "update_login_s"), ("Reboot to healthy, committed", "update_commit_seen_s"), ("`rauc install` of the broken bundle", "install_broken_s"), ("Broken trial: login", "rollback_trial_login_s"), ("Health monitor reboots by itself", "rollback_health_reboot_s"), ("Rollback to login on good slot", "rollback_good_login_s"), ("Rollback to healthy on good slot", "rollback_good_commit_seen_s")):
    cells = []
    for t in T[:2]:
        a, b = new[t][k], old[t][k]
        c = f(a)
        if isinstance(a, float) and isinstance(b, float): c += f" ({a - b:+.1f})"
        cells.append(c)
    out.append(f"| {lab} | {cells[0]} | {cells[1]} |")
# gaps
out += ["", "### Gaps (Debian minus Buildroot; Pi minus x86), new vs previous run", "| Metric | Deb-BR Pi | Deb-BR x86 | Pi-x86 BR | Pi-x86 Deb |", "|---|---|---|---|---|"]
def gap(d, k):
    g = lambda t: d[t][k]
    vals = [(g("pi4-debian"), g("pi4-buildroot")), (g("x86-debian"), g("x86-buildroot")), (g("pi4-buildroot"), g("x86-buildroot")), (g("pi4-debian"), g("x86-debian"))]
    return [None if a is None or b is None or isinstance(a, tuple) else a - b for a, b in vals]
for lab, k, nd in (("Squashfs MB", "rootfs_squashfs_bytes", 0), ("Rootfs used MB", "rootfs_used_uncompressed_bytes", 0), (".raucb MB", "raucb_bytes", 0), ("Normal health s", "normal_median_health_commit_seen", 1), ("Normal HTTP 200 s", "normal_median_http200", 1), ("First health s", "first_health_commit_seen", 1), ("Idle memory used MiB", "mem", 0), ("Userspace PSS MiB", "pss", 0), ("Services", "svc", 0), ("Modules", "mod", 0)):
    a, b = gap(new, k), gap(old, k)
    sc = 1e6 if "bytes" in k else 1
    cells = []
    for x, y in zip(a, b):
        cells.append("n/a" if x is None else f"{x / sc:+.{nd}f} (was {'n/a' if y is None else f'{y / sc:+.{nd}f}'})")
    out.append(f"| {lab} | " + " | ".join(cells) + " |")
Path(NEW / "tables.md").write_text("\n".join(out) + "\n")
print("\n".join(out))
