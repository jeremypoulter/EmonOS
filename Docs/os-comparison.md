# Buildroot and Debian comparison and base OS decision (#64)

## Decision record

**2026-12-31: the base OS will be Debian, at least initially.** Decided by the
maintainer. Buildroot is no longer part of automatic CI. Most of its code stays
in the repository (`buildroot/`, `buildroot-external/`, `build-buildroot.yml`)
and can be built by hand with the "Buildroot (manual)" workflow, because it may
be revisited. Issues that only concern Buildroot are disregarded for now and
carry the `buildroot` label (#64). The scheduled Buildroot and Ubuntu builder
bump jobs are switched to manual runs for the same reason.

Earlier decision, **2026-12-07**: both builds kept in parallel after the first
measurements, with no final base OS chosen. Both build from shared assembly
code (`common/`, PR 177), reach the same tests (131 pass on each Pi 4 and x86
target) and ship the same partition layout. The comparison below was made on
each main build up to that point and is kept for reference; it is no longer
refreshed automatically. Anything that would make Debian unsuitable (for
example, a security fix only Buildroot can take) must be raised in a new issue.

## How the numbers are made

`tools/compare/` (see its README) on the Pi 4 bench and QEMU/KVM, one run per
cell, so differences of a few seconds or MiB are noise. The report below is
from main 74471cb (CI run 52319216218); deltas are against fa9fa01.

## 1. Key checks

**(a) Pi first boot: both images reach healthy without a reboot; the preload retry fired on Buildroot again.**

| | Pi BR | Pi Deb |
|---|---|---|
| Login | 26.9 s (+0.5) | 28.4 s (+0.5) |
| HTTP 200 | 408.0 s (+1.4) | 312.9 s (+6.7) |
| Health committed | 420.0 s (+6.7) | 323.2 s (+6.4) |
| Preload unit active (kernel uptime) | 18.6 -> 361.1 s | 20.6 -> 264.5 s |
| Health record `preload_wait_seconds` / `elapsed_seconds` | 352 / 46 | 256 / 42 |
| Preload attempts | 2 (first failed) | 1 |
| Reboots during first boot | 0 | 0 |

- Pi Buildroot: the clock stepped from the 2026-12-03 built-in epoch to 2026-12-28 at 16:15:06, in the middle of `docker load`. The first attempt failed at 16:16:01 (`failed to ingest ... commit failed: lease doe[s not exist]`), the retry loop in `emonos-preload.service` reloaded all four images (done 16:20:19) and the unit ended `success`, `NRestarts=0`, `systemctl --failed` empty, `emonos-app` started once. The failed attempt plus reload cost about 90 s over a clean load (clean BR first boot in fa9fa01 run 2 was 330 s). This is the same race as in fa9fa01 BR run 1 (413 s with retry), so the retry path has now fired in 2 of the 3 BR first boots measured over the last two comparisons.
- Pi Debian: the clock step (17:04:42) happened 2 s before the preload started (17:04:44), so no failure and no retry, as in fa9fa01. The race is about whether the first `docker load` straddles the step; it is timing dependent, not image dependent.
- x86 first boots (no clock step): BR login 12.5 s, HTTP 200 44.6 s, health 51.3 s; Debian 12.6 / 41.6 / 54.6 s.
- Pi first boot vs fa9fa01: BR +6.7 s and Deb +6.4 s health. Both are within one-run noise; they do not show a build-sharing effect (the extra first-boot work, p6 grow + trim of the 14.7 GB data partition, is the same on both images).

**(b) Factory slot B is `bad`** on all four images (`rauc status`: kernel.0/A `good`, kernel.1/B `bad`), seen on the first boot and normal1 of every image.

**(c) Health probe logins.** `/mnt/data/health/probe-api-key` (33 bytes) exists after first boot on all four images. Rate-limit counters after first boot: `auth` 2, `register` 1 on all four; on normal boot 1 the counters are empty (cached key, no login).

**(d) Package versions, Pi vs x86 within each distro and between distros: unchanged since fa9fa01.** `versions.json` and `versions-debian-diff.md` read from the four rootfs are byte-identical in content to the fa9fa01 ones (diff empty), and the Debian `packages.txt` lists are identical. Details in versions.md.
- Debian: 188 of the 189 packages common to Pi and x86 have identical versions (`grep 3.11-4+b1` vs `3.11-4` is a binNMU suffix). Pi-only: `linux-image 6.18.65-1+rpt1`, `raspi-firmware`; x86-only: cloud kernel and the GRUB dependencies. docker-ce 29.10.2, containerd.io 2.4.3, compose 5.8.1, systemd 257.13, libc6 2.41-12+deb13u6, RAUC 1.13, openssl 3.5.10 identical on both architectures.
- Buildroot: Docker 29.10.1, containerd 2.3.7, runc 1.5.3, compose 5.7.0, systemd 262.2, glibc 2.44, RAUC 1.15.2, OpenSSH 10.6p2, curl 8.23.0, BusyBox 1.38.0, Python 3.14.10, util-linux 2.41.5 identical on Pi and x86. The versioned shared libraries match by file name except the loader and `liblzma 5.8.4`/xz tools (Pi only, `BR2_PACKAGE_XZ=y`). Buildroot package symbols differ only by architecture items (RPi firmware/kernel/DTB on Pi, EDK2 on x86).
- Between variants (unchanged by design): Pi kernel 6.12.61 vs 6.18.65+rpt, x86 6.12.47 vs 6.12.122 cloud; systemd 262 vs 257; Docker 29.10.1 vs 29.10.2; containerd 2.3.7 vs 2.4.3; compose 5.7.0 vs 5.8.1; RAUC 1.15.2 vs 1.13.

**(e) Partition layout: the two Pi images are now identical.** Both ship the same GPT: p1 `boot` 16 MiB (vfat control files), p2/p3 `kernel-a`/`kernel-b` 64 MiB, p4/p5 `system-a`/`system-b` 512 MiB, p6 `data` (2.4 GiB in the image, grown at first boot to fill the card: 14.7 GB on this 16 GB card, on both images). Image file size is 3,813,507,072 bytes apparent for both (BR was 3,805,118,464: boot partition 8 -> 16 MiB; the old Debian Pi image was 7.67 GB apparent with a 6 GiB data partition, so the image is half the size and the first-boot grow does the rest). x86 layout is unchanged (boot/kernel-a/system-a/kernel-b/system-b/bootstate/data, 32 MiB kernel slots).

## 2. Python 3 cost on Buildroot (rootfs read directly)
| | Pi BR | Pi Deb | x86 BR | x86 Deb |
|---|---|---|---|---|
| Python | 3.14.10 | 3.13.5 | 3.14.10 | 3.13.5 |
| `/usr/lib/python3*` | 15.3 MB | 27.2 MB | 15.7 MB | 25.5 MB |
| libpython | 5.7 MB (shared) | static in python3.13 | 5.7 MB | static |
| .py / .pyc files | 7 / 551 | 614 / 604 | 8 / 551 | 615 / 604 |
| Supervisor PSS / RSS (MiB) | 16.8 / 18.3 | 17.7 / 22.5 | 16.8 / 18.8 | 18.7 / 23.9 |

Identical to fa9fa01 (same file counts and sizes; supervisor memory within 1 MiB).

## 3. Update and rollback (Pi 4, one run each, all figures direct)
Each image's own `.raucb` (0.1.0) installed into the inactive slot B and committed; then the broken update (masks `emonos-app.service` on the new slot's cmdline in `kernel-a`, which mounts by partition label on the new layout) rolled back by itself after the 300 s health window and wrote a failure record (`application service not active`, 300 s, `preload_wait_seconds` 0). Rollback is dominated by the 300 s health window. Final state: slot B (the first update) running, A bad; the card stays in that state.

(Table in section 4.)

## 4. Tables with deltas vs fa9fa01
### Image sizes (delta vs fa9fa01 in brackets)
| | Pi BR | Pi Deb | x86 BR | x86 Deb |
|---|---|---|---|---|
| CI artifact zip | 1.16 GB | 1.71 GB | 1.50 GB | 1.95 GB |
| .raucb bundle | 144 MB | 185 MB | 127 MB | 200 MB |
| Rootfs squashfs | 132 MB | 164 MB | 120 MB | 178 MB |
| Rootfs used uncompressed | 365 MB | 523 MB | 363 MB | 510 MB |
| .img zstd -3 (Pi Deb: CI .zst) | 723 MB | n/a | 698 MB | 842 MB |

### Boot, seconds from power-on (delta vs fa9fa01)
| | Pi BR | Pi Deb | x86 BR | x86 Deb |
|---|---|---|---|---|
| First boot: login | 26.9 (+0.5) | 28.4 (+0.5) | 12.5 (-0.3) | 12.6 (-0.1) |
| First boot: HTTP 200 | 408 (+1.4) | 312.9 (+6.7) | 44.6 (+3.0) | 41.6 (+1.0) |
| First boot: health committed | 420 (+6.7) | 323.2 (+6.4) | 51.3 (-0.3) | 54.6 (+6.0) |
| Normal login (median of 3) | 25 (+0.4) | 26.8 (+0.2) | 12 (-0.1) | 12.6 (+0.2) |
| Normal HTTP 200 (median) | 52.8 (+0.2) | 51.2 (+1.4) | 11.6 (+0.1) | 12 (+0.4) |
| Normal health committed (median) | 55 (+0.3) | 54.1 (+0.2) | 17.3 | 17.9 (+0.2) |
| Clean poweroff (range) | 13.6-15.4 | 14.0-15.4 | 11.0-11.2 | 11.4-91.0 |

### Idle (stack running, 60 s window 5 min after healthy; delta vs fa9fa01)
| | Pi BR | Pi Deb | x86 BR | x86 Deb |
|---|---|---|---|---|
| CPU busy % (all cores) | 3.88 (+0.09) | 3.97 (-0.03) | 3.84 (-0.03) | 4.86 (-0.43) |
| Context switches/s | 2461 (+68) | 2457 (-53) | 799 (+1) | 1509 (-14) |
| Disk writes kB/s | 2.1 (-0.4) | 2.5 (-0.1) | 2.5 | 2.8 (+0.2) |
| Memory used MiB (total-available) | 403 (-1) | 436 (+4) | 306 (+8) | 535 (-17) |
| Userspace PSS sum MiB | 447 (+1) | 471 (+1) | 447 (+1) | 541 (-5) |
| Cgroup system.slice MiB | 643 (+1) | 710 | 650 (-1) | 779 (-3) |
| Userspace processes | 42 | 45 | 42 | 45 |
| Running services | 12 | 14 | 12 | 14 |
| Modules loaded | 50 | 63 | 0 | 81 |
| Stack stopped: memory used MiB | 243 (+12) | 281 (+4) | 137 (+5) | 358 (+11) |
| Stack + Docker stopped: memory used MiB | 194 | 207 (-7) | 93 (+2) | 286 (+4) |
| Kernel | 6.12.61-v8 | 6.18.65+rpt-rpi-v8 | 6.12.47 | 6.12.122+deb13-cloud-amd64 |
| Docker / containerd | 29.10.1 / 2.3.7 | 29.10.2 / v2.4.3 | 29.10.1 / 2.3.7 | 29.10.2 / v2.4.3 |
| systemd / RAUC | 262 / 1.15.2 | 257 / 1.13 | 262 / 1.15.2 | 257 / 1.13 |

### Pi update and rollback, seconds (delta vs fa9fa01)
| | Pi BR | Pi Deb |
|---|---|---|
| `rauc install` (0.1.0 own bundle) | 33.5 (+0.6) | 34.3 (+0.3) |
| Reboot to login | 39.2 (+0.6) | 41.6 (+0.1) |
| Reboot to healthy, committed | 69.1 (-11.7) | 71.8 (-6.1) |
| `rauc install` of the broken bundle | 32.2 (-0.1) | 33.9 (+0.6) |
| Broken trial: login | 38.4 (+0.4) | 40.5 (-0.2) |
| Health monitor reboots by itself | 333.7 (+0.2) | 337.6 (+2.9) |
| Rollback to login on good slot | 358.4 (+0.9) | 363.9 (-1.9) |
| Rollback to healthy on good slot | 385.3 (-2.1) | 400.2 (+5.9) |

### Gaps (Debian minus Buildroot; Pi minus x86), new vs fa9fa01
| Metric | Deb-BR Pi | Deb-BR x86 | Pi-x86 BR | Pi-x86 Deb |
|---|---|---|---|---|
| Squashfs MB | +32 (was +32) | +58 (was +58) | +12 (was +12) | -14 (was -14) |
| Rootfs used MB | +158 (was +158) | +146 (was +146) | +1 (was +1) | +13 (was +13) |
| .raucb MB | +41 (was +41) | +73 (was +73) | +17 (was +17) | -15 (was -15) |
| Normal health s | -0.9 (was -0.8) | +0.6 (was +0.4) | +37.7 (was +37.4) | +36.2 (was +36.2) |
| Normal HTTP 200 s | -1.6 (was -2.8) | +0.4 (was +0.1) | +41.2 (was +41.1) | +39.2 (was +38.2) |
| First health s | -96.8 (was -96.5) | +3.3 (was -3.0) | +368.7 (was +361.7) | +268.6 (was +268.2) |
| Idle memory used MiB | +33 (was +28) | +229 (was +254) | +97 (was +106) | -99 (was -120) |
| Userspace PSS MiB | +24 (was +24) | +94 (was +100) | +0 (was +0) | -70 (was -76) |
| Services | +2 (was +2) | +2 (was +2) | +0 (was +0) | +0 (was +0) |
| Modules | +13 (was +13) | +81 (was +81) | +50 (was +50) | -18 (was -18) |

## 5. What the build sharing changed
- **Sizes: nothing material.** Bundles are byte-identical for Pi Debian (185,329,968), x86 BR (127,269,134) and x86 Debian (199,891,222); Pi BR is +123 kB (144,152,873). Squashfs and used rootfs size are unchanged (Pi BR 132.1 MB / 364.7 MB, Pi Deb 164.2 MB / 523.0 MB, x86 BR 119.9 / 363.2, x86 Deb 178.3 / 509.7). The CI artifacts differ by at most 0.7 MB. Debian minus Buildroot is still +32 MB (Pi) / +58 MB (x86) squashfs and +41 / +73 MB bundle.
- **Image file and layout:** the biggest change. The Pi Buildroot and Pi Debian images now have the same GPT and the same 3.81 GB image file; the Debian Pi image is half its previous size (7.67 GB -> 3.81 GB apparent; the CI `.zst` is 803 MB vs 803 MB, so the compressed artifact is unchanged) because the data partition in the image is 2.4 GiB and is grown on first boot. The BR boot partition grew 8 -> 16 MiB and kernel slots are 64 MiB on both Pi images. In the artifact zips, Buildroot's `system.img`/`kernel.img` are padded slot images (512 / 64 MiB on Pi, 512 / 32 MiB on x86), so file sizes of those two files no longer reflect the content; use the squashfs header.
- **Boot times:** unchanged within noise. Normal boots to healthy (median): Pi BR 55.0 s (+0.3), Pi Deb 54.1 s (+0.2), x86 BR 17.3 s, x86 Deb 17.9 s (+0.2); HTTP 200 52.8 / 51.2 / 11.6 / 12.0 s. The Pi BR to Pi Deb normal-boot gap stays within about 1 s (BR 0.9 s slower to commit). First boots +6 s on both Pis (one run each, noise). Clean poweroff 13.6-15.4 s (Pi), 11.0-11.2 s (x86 BR); x86 Debian had two intermittent 91 s poweroffs (see below).
- **Update/rollback:** same timings as before. The new GPT has no effect on the installs (33.5 s BR / 34.3 s Deb, broken bundle 32.2 / 33.9 s). Reboot to healthy after the update is 69.1 s (BR) / 71.8 s (Deb), 12 and 6 s faster than fa9fa01 (single runs; fa9fa01 BR was the outlier). Rollback to healthy on the good slot: 385.3 s (BR) / 400.2 s (Deb), now measured directly for Debian (fa9fa01: reconstructed 394.3 s).
- **Versions:** Debian vs Buildroot and Pi vs x86: see 1(d), unchanged. All four images were built from the same package set as fa9fa01.
- **Memory/CPU at idle:** unchanged within noise: Pi BR 403 MiB, Pi Deb 436, x86 BR 306, x86 Deb 535; x86 Debian idle CPU back to 4.9% (fa9fa01 5.3%).

## 6. pytest (`tests/run.sh`, tests from 74471cb, default skips, clean state, slot A)
- Pi Buildroot: **131 passed, 12 skipped** (opt-in `EMONOS_RUN_*` tests not enabled). The host-side rauc tests ran against the artifact's own `host/bin/rauc` 1.15.2.
- Pi Debian (`EMONOS_VARIANT=debian`, run after first boot + normals + idle): **131 passed, 12 skipped** (the artifact has no `host/` or keyring, so host rauc 1.15.1 from apt is used and `test_rauc_bundle_payloads` takes the manifest-only branch; the two fa9fa01 failures are fixed).
- x86 VM suite (`tests/run.sh x86-64-vm`, QEMU snapshot boot, KVM): **131 passed, 12 skipped** in 126 s (BR) and 133 s (Debian).
- Raw `-rA` output: `pi4-*/pytest/pytest.txt`, `x86-*/pytest/pytest.txt`.

## Intermittent: x86 Debian clean poweroff took 91 s twice
In the x86 Debian measurement run, 2 of the 4 poweroffs (after normal1 and after normal2) took 90.9 s and 91.0 s instead of 11.4 s. The serial log shows docker, containerd and the overlay mounts stopped within 11.4 s, then nothing until `serial-getty@ttyS0.service` stopped at t=90.06 s (the 90 s default stop timeout, then SIGKILL of the console login session), after which poweroff completed (`x86-debian/serial.log`, lines ~1960-2055). The other two poweroffs in that run (after first boot and at the end) were 11.7 and 11.4 s, and a diagnostic of 7 further boot + poweroff cycles on the same disk (`x86-debian-poweroff/`, 4 + 3 cycles, with the same login/boot path) all took 11.3-11.4 s, so I cannot reproduce it. The same sequence on x86 Buildroot and on both Pi images was never slow, and fa9fa01 had none in 5 poweroffs. It only delays shutdown (the root shell on the harness's serial console holds the getty); no failure of the health or boot path. Worth watching but not a regression I can pin to PR 177 with this data.

## Not done / caveats
- One run per cell. Update/rollback is one run per image; the power-cut matrix and the opt-in `EMONOS_RUN_*` pytest cases were not run. Pi first boots: one per image this time (BR retry path exercised once; the fa9fa01 BR run 2 without retry was 330 s).
- One SD card (16 GB, grown data partition 14.7 GB). Card trim/wear state can move first-boot times.
- Pi boots here use the Raspberry Pi firmware path with tryboot; the x86 numbers are QEMU/KVM on the bench host, not hardware.
- x86 runs did collect the extras (preload journal, redis counters) this time.
- Bench left idle: Pi shut down cleanly and powered off (Tasmota OFF), SD mux on the Pi side. The card holds slot B running the committed first-update image (Debian) after the rollback test.

Raw data (kept on the bench, not in the repository): per-target dirs (`serial.log`, `timings.json`, `extras-*.txt`, `boot-*.txt`, idle dumps, `update.json`, `image-facts.txt`, `pytest/`), `summary.csv`, `tables.md`, `versions.json`, `versions.md`, `versions-debian-diff.md`, `x86-debian-poweroff/`, `scripts/`.
