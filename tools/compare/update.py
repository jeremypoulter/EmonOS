#!/usr/bin/env python3
"""One A->B update, then one deliberately broken update with autonomous rollback.

usage: update.py <pi4-buildroot|pi4-debian>
Starts from the running system (slot A committed). The same image bundle is
installed both times; the "broken" one is made by masking emonos-app.service on
the freshly written slot's kernel command line.
"""
import functools, hashlib, http.server, json, socket, sys, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from measure import ROOT, Console, HttpPoll


def serve(directory, towards):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect((towards, 9))
    host = s.getsockname()[0]
    s.close()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer((host, 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}"


def uptime(c):
    return float(c.run("cut -d' ' -f1 /proc/uptime").split()[-1])


def wait_health(c, timeout=600):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        state = c.run("systemctl is-active emonos-health").split()
        if state and state[-1] == "active":
            return
        time.sleep(3)
    raise RuntimeError("health did not commit")


def slot(c):
    return c.run("sed -n 's/.*rauc.slot=\\([AB]\\).*/\\1/p' /proc/cmdline").split()[-1]


def install(c, path):
    start = uptime(c)
    out = c.run(f"rauc install {path}", timeout=900, check=True)
    return round(uptime(c) - start, 1), out


def clear_limit(c):
    c.run("docker exec emonos-redis-1 sh -c \"redis-cli --scan --pattern 'emoncmsratelimit:*' | xargs -r redis-cli del\"; sync")


def reboot(c, label):
    clear_limit(c)
    c.mark(label)
    c.send("systemctl reboot\n")


def main():
    name = sys.argv[1]
    c = Console(name)
    ip = (c.out / "ip.txt").read_text().strip()
    c.open_pi()
    c.login()
    wait_health(c)
    assert slot(c) == "A"
    art = ROOT / "art" / name
    bundle = next(p for p in (art / "images/emonos-rpi4.raucb", art / "emonos-rpi4.raucb") if p.exists())
    result = {"bundle": bundle.name, "bundle_bytes": bundle.stat().st_size}
    server, url = serve(bundle.parent, ip)
    target = "/mnt/data/compare.raucb"
    start = uptime(c)
    c.run(f"curl -fsS --max-time 600 {url}/{bundle.name} -o {target}", timeout=620, check=True)
    result["download_s"] = round(uptime(c) - start, 1)
    server.shutdown()
    expected = hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert expected in c.run(f"sha256sum {target}", check=True)
    c.run("sync; echo 3 > /proc/sys/vm/drop_caches")

    # Update A -> B
    result["install_s"], out = install(c, target)
    (c.out / "update-install.log").write_text(out + "\n")
    print(name, "download", result["download_s"], "install", result["install_s"], flush=True)
    reboot(c, "update-reboot")
    poll = None
    shutdown, _ = c.wait(r"Restarting sys|Rebooting\.|Booting Linux|MESS:", 300)
    result["update_shutdown_s"] = round(shutdown, 1)
    poll = HttpPoll(c, ip)  # started once the old system is down
    login, _ = c.wait(r"emonos login: ", 300)
    result["update_login_s"] = round(login, 1)
    time.sleep(1)
    c.login()
    wait_health(c)
    result["update_commit_seen_s"] = round(time.monotonic() - c.t0, 1)
    result["update_http200_s"] = poll.first and round(poll.first, 1)
    assert slot(c) == "B", "update did not boot B"
    result["update_health_record"] = json.loads(c.run("jq -c . /mnt/data/health/last-good.json"))
    (c.out / "rauc-status-after-update.txt").write_text(c.run("rauc status --detailed") + "\n")
    print(name, "update", {k: v for k, v in result.items() if k.startswith("update_") and k != "update_health_record"}, flush=True)

    # Broken update B -> A, autonomous rollback to B
    result["install_broken_s"], out = install(c, target)
    (c.out / "rollback-install.log").write_text(out + "\n")
    c.run("mkdir -p /run/ka && mount /dev/disk/by-partlabel/kernel-a /run/ka", check=True)
    before = c.run("cat /run/ka/cmdline.txt", check=True)
    assert "rauc.slot=A" in before
    c.run("sed -i '1s/$/ systemd.mask=emonos-app.service/' /run/ka/cmdline.txt", check=True)
    result["broken_cmdline"] = c.run("cat /run/ka/cmdline.txt", check=True)
    c.run("umount /run/ka && sync", check=True)
    reboot(c, "rollback-reboot")
    c.wait(r"Restarting sys|Rebooting\.|Booting Linux|MESS:", 300)
    c.clear()
    login, _ = c.wait(r"emonos login: ", 300)
    result["rollback_trial_login_s"] = round(login, 1)
    c.clear()
    print(name, "broken trial at login", login, flush=True)
    # No request from the host: the health monitor must reboot by itself.
    down, _ = c.wait(r"Restarting sys|Rebooting\.|Booting Linux|MESS:", 600)
    result["rollback_health_reboot_s"] = round(down, 1)
    c.clear()
    poll = HttpPoll(c, ip)
    login, _ = c.wait(r"emonos login: ", 300)
    result["rollback_good_login_s"] = round(login, 1)
    time.sleep(1)
    c.login()
    wait_health(c)
    result["rollback_good_commit_seen_s"] = round(time.monotonic() - c.t0, 1)
    result["rollback_good_http200_s"] = poll.first and round(poll.first, 1)
    assert slot(c) == "B", "did not roll back to B"
    result["rollback_failure_record"] = c.run("cat $(ls -t /mnt/data/health/failures/*.json | head -1)")
    (c.out / "rauc-status-after-rollback.txt").write_text(c.run("rauc status --detailed") + "\n")
    c.run(f"rm -f {target}; sync")
    (c.out / "update.json").write_text(json.dumps(result, indent=2))
    print(name, json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
