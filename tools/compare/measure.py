#!/usr/bin/env python3
"""Boot/idle measurements for one EmonOS image over its serial console.

usage: measure.py <pi4-buildroot|pi4-debian|x86-buildroot|x86-debian> <phase>...
phases: first, normal, idle, off
Set EMONOS_COMPARE_DIR (and EMONOS_PI_SERIAL for the Pi targets); see README.md.
"""
import base64, json, os, re, subprocess, sys, threading, time, urllib.request
from pathlib import Path

ROOT = Path(os.environ["EMONOS_COMPARE_DIR"])  # work directory: art/, <target>/ output
PI_SERIAL = os.environ.get("EMONOS_PI_SERIAL", "")  # /dev/serial/by-path/... of the Pi console
FLASH = os.environ.get("EMONOS_FLASH", str(Path(__file__).resolve().parents[2] / "flash.sh"))
TASMOTA = os.environ.get("EMONOS_TASMOTA_URL", "http://172.16.0.137")
HTTP_PORT = 18080
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[=>()][A-Z0-9]?|\r|\x00")


def power(state):
    subprocess.run([FLASH, state], check=True, stdout=subprocess.DEVNULL)


class Console:
    def __init__(self, name):
        self.name = name
        self.pi = name.startswith("pi4")
        self.out = ROOT / name
        self.buf = ""
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        self.n = 0
        self.proc = self.port = None
        self.log = open(self.out / "serial.log", "a", buffering=1)
        self.partial = ""

    def _reader(self, read):
        while True:
            try:
                data = read()
            except Exception:
                return
            if data is None:
                return
            if not data:
                continue
            now = time.monotonic() - self.t0
            text = data.decode("utf-8", "replace")
            with self.lock:
                self.buf += text
            self.partial += text
            *lines, self.partial = self.partial.split("\n")
            for line in lines:
                self.log.write(f"[{now:9.3f}] {ANSI.sub('', line)}\n")

    def open_pi(self):
        import serial
        self.port = serial.Serial(PI_SERIAL, 115200, timeout=0.1, exclusive=True)
        self.port.reset_input_buffer()
        threading.Thread(target=self._reader, args=(lambda: self.port.read(self.port.in_waiting or 1),), daemon=True).start()

    def start_qemu(self):
        image_dir = ROOT / "art" / self.name / "images"
        disk = ROOT / "vm" / f"{self.name}.raw"
        args = ["qemu-system-x86_64", "-machine", "q35", "-accel", "kvm", "-cpu", "host",
                "-smp", "2", "-m", "2G", "-bios", str(image_dir / "OVMF.fd"),
                "-drive", f"file={disk},format=raw,if=virtio,aio=threads",
                "-nic", f"user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:{HTTP_PORT}-:80",
                "-device", "i6300esb", "-watchdog-action", "reset",
                "-display", "none", "-monitor", "none", "-serial", "stdio"]
        (self.out / "qemu-command.txt").write_text(" ".join(args) + "\n")
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._reader, args=(lambda: os.read(self.proc.stdout.fileno(), 4096) or None,), daemon=True).start()

    def mark(self, label):
        with self.lock:
            self.buf = ""
        self.t0 = time.monotonic()
        self.log.write(f"===== {label} {time.strftime('%FT%T')} =====\n")

    def power_on(self, label):
        """Start the machine; t=0 is the power-on request / QEMU spawn."""
        self.mark(label)
        if self.pi:
            if not self.port:
                self.open_pi()
            # Same single toggle flash.sh sends; t0 is when it is requested.
            state = urllib.request.urlopen(TASMOTA + "/?m=1", timeout=5).read().decode()
            assert ">OFF</td>" in state, "power is not off"
            self.t0 = time.monotonic()
            urllib.request.urlopen(TASMOTA + "/?m=1&o=1", timeout=5).read()
        else:
            self.t0 = time.monotonic()
            self.start_qemu()

    def send(self, text):
        data = text.encode()
        if self.pi:
            for i in range(0, len(data), 16):
                self.port.write(data[i:i + 16])
                self.port.flush()
                time.sleep(0.004)
        else:
            self.proc.stdin.write(data)

    def wait(self, pattern, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                m = re.search(pattern, ANSI.sub("", self.buf))
            if m:
                return time.monotonic() - self.t0, m
            time.sleep(0.05)
        raise TimeoutError(f"{pattern!r} not seen in {timeout}s")

    def clear(self):
        with self.lock:
            self.buf = ""

    def login(self):
        for _ in range(5):
            self.clear()
            self.send("\n")
            try:
                _, m = self.wait(r"(login: |# )", 8)
                if m.group(1) == "login: ":
                    self.clear()
                    self.send("root\n")
                    self.wait(r"# ", 30)
                self.send("dmesg -n 1; stty -echo cols 500; export SYSTEMD_PAGER=cat PAGER=cat\n")
                time.sleep(1)
                self.run("true", timeout=20)
                return
            except (TimeoutError, RuntimeError):
                time.sleep(3)
        raise RuntimeError("login failed")

    def run(self, command, timeout=120, check=False):
        self.n += 1
        n = f"{self.n}x{int(time.time()) % 100000}"
        self.clear()
        self.send(f'echo "B""_{n}"; {{ {command} ; }} 2>&1; echo "E""_{n} $?"\n')
        _, m = self.wait(rf"(?s)B_{n}\n(.*?)E_{n} (\d+)", timeout)
        out, rc = m.group(1), int(m.group(2))
        if check and rc:
            raise RuntimeError(f"{command}: rc={rc}\n{out}")
        return out.rstrip("\n")

    def put(self, path, content):
        data = base64.b64encode(content.encode()).decode()
        self.run(f": > {path}.b64", check=True)
        for i in range(0, len(data), 400):
            self.run(f"echo {data[i:i + 400]} >> {path}.b64", check=True)
        self.run(f"base64 -d {path}.b64 > {path}", check=True)

    def ip(self):
        if not self.pi:
            return f"127.0.0.1:{HTTP_PORT}"
        for _ in range(60):
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", self.run("ip -4 -o addr show scope global | grep -v -e docker -e br- -e veth"))
            if m:
                return m.group(1)
            time.sleep(2)
        raise RuntimeError("no IP address")

    def poweroff(self):
        self.run("docker exec emonos-redis-1 sh -c \"redis-cli --scan --pattern 'emoncmsratelimit:*' | xargs -r redis-cli del\"; sync")
        self.clear()
        self.t0 = time.monotonic()
        self.send("systemctl poweroff\n")
        if self.pi:
            took, _ = self.wait(r"reboot: Power down|reboot: System halted|Reached target poweroff.target", 240) if True else (None, None)
            time.sleep(3)
            power("off")
            time.sleep(8)
        else:
            self.proc.wait(timeout=240)
            took = time.monotonic() - self.t0
            self.proc = None
        return round(took, 1)


class HttpPoll:
    """Polls the web app from the host; records first HTTP 200."""

    def __init__(self, console, address):
        self.first = None
        self.stop = False
        self.console = console
        self.address = address
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while not self.stop and self.first is None:
            try:
                with urllib.request.urlopen(f"http://{self.address}/", timeout=3) as r:
                    if r.status == 200:
                        self.first = time.monotonic() - self.console.t0
                        return
            except Exception:
                pass
            time.sleep(0.5)


TIMING = ("for u in docker containerd emonos-preload emonos-app emonos-health; do echo $u "
          "$(systemctl show -p InactiveExitTimestampMonotonic --value $u) "
          "$(systemctl show -p ActiveEnterTimestampMonotonic --value $u); done")


def boot(c, label, known_ip, health_timeout):
    c.power_on(label)
    poll = None
    if known_ip:
        poll = HttpPoll(c, known_ip)
    login, _ = c.wait(r"emonos login: ", 600)
    time.sleep(1)
    c.login()
    address = c.ip()
    if not poll:
        poll = HttpPoll(c, address)
    deadline = time.monotonic() + health_timeout
    committed = None
    while time.monotonic() < deadline:
        state = c.run("systemctl is-active emonos-health").strip().splitlines()
        if state and state[-1] == "active":
            committed = time.monotonic() - c.t0
            break
        if state and state[-1] == "failed":
            raise RuntimeError("emonos-health failed:\n" + c.run("journalctl -u emonos-health -n 40 --no-pager"))
        time.sleep(3)
    assert committed, "health did not commit"
    while poll.first is None and time.monotonic() < deadline:
        time.sleep(1)
    poll.stop = True
    units = {}
    for line in c.run(TIMING).splitlines():
        p = line.split()
        if len(p) == 3:
            units[p[0]] = {"start_s": round(int(p[1]) / 1e6, 2), "active_s": round(int(p[2]) / 1e6, 2)}
    analyze = c.run("systemd-analyze time")
    result = {
        "label": label, "login_s": round(login, 1),
        "http200_s": poll.first and round(poll.first, 1),
        "health_commit_seen_s": round(committed, 1),
        "units_monotonic": units, "systemd_analyze": analyze,
        "health_record": c.run("cat /mnt/data/health/last-good.json"),
        "address": address,
    }
    (c.out / f"boot-{label}.txt").write_text(
        analyze + "\n\n" + c.run("systemd-analyze blame --no-pager | head -40") + "\n\n"
        + c.run("systemd-analyze critical-chain --no-pager") + "\n\n"
        + c.run("systemd-analyze critical-chain --no-pager emonos-app.service") + "\n\n"
        + c.run("dmesg | head -400", timeout=300) + "\n")
    if label in ("first", "normal1"):
        extra = []
        for cmd in ("rauc status --detailed", "journalctl -b -u emonos-preload --no-pager | cut -c1-300",
                    "systemctl show emonos-preload -p NRestarts -p Result -p ActiveEnterTimestampMonotonic",
                    "ls -la /mnt/data/health/ /mnt/data/health/failures 2>&1; ls -la /mnt/data/health/probe-api-key 2>&1; cat /mnt/data/health/last-good.json",
                    "docker exec emonos-redis-1 sh -c 'redis-cli --scan --pattern \"emoncmsratelimit:*\" | while read k; do echo $k $(redis-cli get $k); done' 2>&1",
                    "date; journalctl -b --no-pager | grep -i -E 'clock|Initial clock|built-in epoch' | cut -c1-200",
                    "systemctl --failed --no-pager --no-legend"):
            try:
                extra.append(f"$ {cmd}\n" + c.run(cmd, timeout=90))
            except Exception as e:
                extra.append(f"$ {cmd}\n!! {e}")
        (c.out / f"extras-{label}.txt").write_text("\n\n".join(extra) + "\n")
    path = c.out / "timings.json"
    data = json.loads(path.read_text()) if path.exists() else []
    data.append(result)
    path.write_text(json.dumps(data, indent=2))
    print(c.name, label, "login", result["login_s"], "http", result["http200_s"], "health", result["health_commit_seen_s"], flush=True)
    return address


def main():
    name, phases = sys.argv[1], sys.argv[2:]
    c = Console(name)
    ipfile = c.out / "ip.txt"
    ip = ipfile.read_text().strip() if ipfile.exists() else None
    if not c.pi:
        ip = f"127.0.0.1:{HTTP_PORT}"
    attached = False
    try:
        for phase in phases:
            if phase == "first":
                # Pi: card freshly flashed and power left off by flash step.
                ip = boot(c, "first", None if c.pi else ip, 3900)
                attached = True
            elif phase == "normal":
                for i in (1, 2, 3):
                    if attached:
                        print(c.name, "poweroff took", c.poweroff(), flush=True)
                    ip = boot(c, f"normal{i}", ip, 900)
                    attached = True
            elif phase == "idle":
                if not attached:
                    if c.pi:
                        c.open_pi()
                        c.login()
                    else:
                        ip = boot(c, "idle-boot", ip, 900)
                    attached = True
                idle(c)
            elif phase == "off":
                if not attached:
                    c.open_pi()
                    c.login()
                print(c.name, "poweroff took", c.poweroff(), flush=True)
                attached = False
            ipfile.write_text(ip or "")
    finally:
        if c.proc and c.proc.poll() is None:
            c.proc.terminate()
            c.proc.wait(timeout=30)


def idle(c):
    c.put("/run/collect.sh", (ROOT / "scripts/collect.sh").read_text())

    def collect(tag):
        out = c.run(f"sh /run/collect.sh >/run/collect-{tag}.txt 2>&1; echo done", timeout=400)
        assert "done" in out
        text = c.run(f"cat /run/collect-{tag}.txt", timeout=600)
        (c.out / f"{tag}.txt").write_text(text + "\n")
        print(c.name, "collected", tag, flush=True)

    uptime = float(c.run("cut -d' ' -f1 /proc/uptime").split()[-1])
    commit = int(c.run("systemctl show -p ActiveEnterTimestampMonotonic --value emonos-health").split()[-1]) / 1e6
    wait = max(0, commit + 300 - uptime)
    print(c.name, f"waiting {wait:.0f}s to reach 5 min idle", flush=True)
    time.sleep(wait)
    collect("idle-stack")
    c.run("systemctl stop emonos-app", timeout=300, check=True)
    time.sleep(120)
    collect("idle-no-stack")
    c.run("systemctl stop docker.socket docker containerd", timeout=300)
    time.sleep(60)
    collect("idle-no-docker")
    c.run("systemctl start containerd docker.socket docker && systemctl start emonos-app", timeout=600)


if __name__ == "__main__":
    main()
