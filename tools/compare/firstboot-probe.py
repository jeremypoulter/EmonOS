#!/usr/bin/env python3
"""Fresh-card Pi first boot with continuous state sampling and journal captures.
usage: firstboot-probe.py <dir-name e.g. pi4-buildroot-fb1>   (card flashed, power off)"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from measure import ROOT, Console

name = sys.argv[1]
(ROOT / name).mkdir(exist_ok=True)
c = Console(name)
c.power_on("first")
login, _ = c.wait(r"emonos login: ", 600)
print("login", round(login, 1), flush=True)
time.sleep(1)
c.login()
samples = []
snaps = 0

def snap(tag):
    global snaps
    snaps += 1
    out = []
    for cmd in ("uptime; cat /proc/uptime",
                "systemctl status emonos-preload --no-pager -l",
                "journalctl -b -u emonos-preload -u docker -u containerd -u mnt-data.mount -u emonos-health --no-pager",
                "systemctl list-units --failed --no-pager",
                "df -h /mnt/data; ls -la /mnt/data /mnt/data/preload 2>&1 | head -30",
                "dmesg | tail -60",
                "free -m; ps -eo pid,etime,rss,args --sort=-rss | head -15"):
        try:
            out.append(f"$ {cmd}\n" + c.run(cmd, timeout=60))
        except Exception as e:
            out.append(f"$ {cmd}\n!! {e}")
    (ROOT / name / f"snapshot-{tag}.txt").write_text("\n\n".join(out) + "\n")
    print("snapshot", tag, flush=True)

done_tags = set()
end = time.monotonic() + 1500
while time.monotonic() < end:
    try:
        r = c.run("cut -d' ' -f1 /proc/uptime; for u in emonos-preload emonos-app emonos-health docker; do systemctl is-active $u; done; ls /mnt/data/.preload.done 2>&1 | head -1", timeout=40).split("\n")
    except Exception as e:
        print("sample error", e, flush=True)
        time.sleep(3); continue
    r = [x.strip() for x in r]
    t = time.monotonic() - c.t0
    samples.append({"t": round(t, 1), "r": r})
    up = float(r[0]) if r and r[0].replace(".", "").isdigit() else 0
    st = dict(zip(("up", "preload", "app", "health", "docker", "marker"), r + [""] * 6))
    if st["preload"] == "failed" and "failed" not in done_tags:
        done_tags.add("failed"); snap("preload-failed")
    if up >= 100 and "100" not in done_tags:
        done_tags.add("100"); snap("t100")
    if up >= 330 and "330" not in done_tags:
        done_tags.add("330"); snap("t330")
    if st["health"] == "active":
        break
    time.sleep(2)
snap("end")
(ROOT / name / "samples.json").write_text(json.dumps(samples, indent=0))
print("done health", st, "t", round(time.monotonic() - c.t0, 1), flush=True)
