#!/usr/bin/env python3
"""Read component versions directly from the unpacked rootfs of all four images and diff Pi vs x86."""
import re, subprocess, json, os
from pathlib import Path
R = Path(__file__).resolve().parent.parent
T = ["pi4-buildroot", "pi4-debian", "x86-buildroot", "x86-debian"]

def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, errors="replace").stdout

def strings_ver(root, relpaths, pattern):
    rx = re.compile(pattern.encode())
    for rp in relpaths:
        p = R / "rootfs" / root / rp
        if p.exists():
            data = p.resolve().read_bytes() if p.is_symlink() else p.read_bytes()
            m = rx.search(data)
            if m:
                g = [x for x in m.groups() if x] if m.groups() else [m.group(0)]
                return g[0].decode(errors="replace")
    return "?"

def dpkg(root):
    f = R / "art" / root / "packages.txt" if root == "pi4-debian" else R / "ev" / "pk-deb-x86" / "packages.txt"
    pk = {}
    for l in f.read_text().splitlines():
        if "=" in l:
            n, v = l.split("=", 1); pk[n] = v
    return pk

res = {}
for t in T:
    d = {}
    root = R / "rootfs" / t
    if "buildroot" in t:
        d["os-release"] = sh(f"grep PRETTY {root}/etc/os-release").strip()
        d["systemd"] = strings_ver(t, ["usr/lib/systemd/systemd"], r"systemd ([0-9]+(?:\.[0-9]+)*)")
        libc = sorted(p.name for p in (root / "usr/lib").glob("libc.so.*")) + sorted(p.name for p in (root/"usr/lib").glob("libc-*.so"))
        d["glibc"] = strings_ver(t, ["usr/lib/libc.so.6"], r"GNU C Library [^\n]*?version ([0-9]+\.[0-9]+)")
        d["busybox"] = strings_ver(t, ["usr/bin/busybox", "bin/busybox"], r"BusyBox v([0-9]+\.[0-9]+\.[0-9]+)")
        d["dockerd"] = strings_ver(t, ["usr/bin/dockerd"], r"([0-9]+\.[0-9]+\.[0-9]+)-?[a-z0-9.]*\s*$|docker/([0-9]+\.[0-9]+\.[0-9]+)") 
        d["containerd"] = strings_ver(t, ["usr/bin/containerd"], r"containerd(?:\.io)?\s+v?([0-9]+\.[0-9]+\.[0-9]+)")
        d["runc"] = strings_ver(t, ["usr/bin/runc"], r"runc version ([0-9]+\.[0-9]+\.[0-9]+)")
        d["rauc"] = strings_ver(t, ["usr/bin/rauc"], r"rauc[ -]v?([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
        d["openssh"] = strings_ver(t, ["usr/sbin/sshd", "usr/bin/ssh"], r"OpenSSH_([0-9]+\.[0-9]+p[0-9]+)")
        d["libcrypto"] = sh(f"ls {root}/usr/lib | grep -E '^libcrypto.so.[0-9.]+$|^libssl.so.[0-9.]+$' | tr '\n' ' '").strip()
        d["curl"] = strings_ver(t, ["usr/bin/curl", "usr/lib/libcurl.so.4"], r"curl[/ ]([0-9]+\.[0-9]+\.[0-9]+)")
        d["jq"] = strings_ver(t, ["usr/bin/jq"], r"jq-([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
        d["python"] = sh(f"ls {root}/usr/lib | grep -E '^python3' | tr '\n' ' '").strip()
        d["python_full"] = strings_ver(t, ["usr/lib/libpython3.14.so.1.0", "usr/bin/python3"], r"(3\.14\.[0-9]+)")
        d["nftables"] = strings_ver(t, ["usr/sbin/nft"], r"nftables v?([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
        d["iptables"] = strings_ver(t, ["usr/sbin/xtables-nft-multi", "usr/sbin/iptables"], r"iptables v?([0-9]+\.[0-9]+\.[0-9]+)")
        d["dbus"] = strings_ver(t, ["usr/bin/dbus-daemon"], r"([0-9]+\.[0-9]+\.[0-9]+)")
        d["util-linux(fstrim)"] = strings_ver(t, ["usr/bin/fstrim", "sbin/fstrim"], r"util-linux[ )]*([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
        d["compose"] = strings_ver(t, ["usr/lib/docker/cli-plugins/docker-compose", "usr/libexec/docker/cli-plugins/docker-compose"], r"v([0-9]+\.[0-9]+\.[0-9]+)")
        d["kernel"] = sh(f"ls {root}/lib/modules 2>/dev/null | head -1").strip() or "(no modules dir)"
    else:
        pk = dpkg(t)
        d["os-release"] = sh(f"grep PRETTY {root}/etc/os-release").strip()
        for k in ("systemd", "libc6", "docker-ce", "docker-compose-plugin", "docker-ce-cli", "containerd.io", "rauc", "openssh-server", "libssl3t64", "curl", "jq", "python3.13-minimal", "python3.13", "nftables", "iptables", "dbus", "util-linux", "coreutils", "bash"):
            d[k] = pk.get(k, "-")
        d["_packages"] = len(pk)
    res[t] = d

(R / "versions.json").write_text(json.dumps(res, indent=1))
for t in T:
    print("==", t)
    for k, v in res[t].items():
        print(f"  {k}: {v}")

# Debian Pi vs x86 full diff
pi, x86 = dpkg("pi4-debian"), dpkg("x86-debian")
lines = ["## Debian: package differences, Pi 4 vs x86 (dpkg status of the rootfs)", ""]
only_pi = sorted(set(pi) - set(x86)); only_x = sorted(set(x86) - set(pi))
diffv = sorted(k for k in set(pi) & set(x86) if pi[k] != x86[k])
lines += [f"Pi packages {len(pi)}, x86 packages {len(x86)}, common {len(set(pi)&set(x86))}, same version {len(set(pi)&set(x86)) - len(diffv)}", ""]
lines += ["Different version:"] + [f"- {k}: Pi {pi[k]} / x86 {x86[k]}" for k in diffv]
lines += ["", "Only on Pi:"] + [f"- {k} {pi[k]}" for k in only_pi]
lines += ["", "Only on x86:"] + [f"- {k} {x86[k]}" for k in only_x]
(R / "versions-debian-diff.md").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
