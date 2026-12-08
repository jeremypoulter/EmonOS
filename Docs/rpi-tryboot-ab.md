# Raspberry Pi A/B updates with tryboot (Pi 4 and 5)

Design for #62. Pi 4 and 5 use the firmware's `tryboot` A/B support instead of
U-Boot. U-Boot stays the plan for older Pis that lack it (decision D3).

## How tryboot works

The firmware reads `autoboot.txt` from the first FAT partition:

```
# [all] boot_partition is the committed slot
[all]
tryboot_a_b=1
boot_partition=2
# [tryboot] boot_partition is used once, after `reboot '0 tryboot'`
[tryboot]
boot_partition=3
```

- A normal reboot always boots `[all] boot_partition`.
- `reboot '0 tryboot'` boots `[tryboot] boot_partition` once; the next reboot
  returns to `[all]`.
- Each boot partition is self-contained: `config.txt`, `cmdline.txt`, kernel,
  device trees, firmware overlays and an initrd if needed.

A trial slot that panics, hangs until the hardware watchdog fires, or loses
power therefore falls back with no boot counters. Committing a slot means
rewriting `[all] boot_partition`.

## Partition layout

| # | Purpose | Notes |
|---|---------|-------|
| 1 | `boot-control` (FAT, small) | `autoboot.txt` and backend state only |
| 2 | `boot-A` (FAT) | firmware, kernel, DTBs, `cmdline.txt` with `rauc.slot=A` |
| 3 | `boot-B` (FAT) | same, `rauc.slot=B` |
| 4 | `system-A` (squashfs) | root filesystem |
| 5 | `system-B` (squashfs) | root filesystem |
| 6 | `data` (ext4) | grows on first boot, as today |

If `autoboot.txt` is missing or invalid the firmware boots partition 1, so
partition 1 may later carry a minimal recovery boot. That is not required for
the first version.

## RAUC integration

RAUC 1.13 has no tryboot backend, so `bootloader=custom` is used with
`common/ota/rauc-tryboot-backend` (`[handlers] bootloader-custom-backend=`). The
boot partitions are RAUC slots of type `vfat` written as raw images, one bundle
image per slot, with the system slot alongside.

| RAUC call | Backend action |
|-----------|----------------|
| `set-primary X` (X not committed) | write `[tryboot]` to X's partition, mark `emonos-pending` |
| `set-primary X` (X committed) | clear pending, `[tryboot]` = committed |
| `get-primary` | trial slot if pending, else committed |
| `set-state X good`, X booted and trial | commit: `[all]` = X, clear pending |
| `set-state X bad` | record bad; if X is the trial, drop it; refused for the committed slot while a trial is pending |
| `get-current` | `rauc.slot=` from `/proc/cmdline` |

Writes go to `autoboot.txt.new`, are synced, then renamed. The existing health
service (`emonos-health`) calls the same mark-good path it uses on x86.

## Buildroot Pi 4 implementation

The Buildroot Pi 4 image uses this design (U-Boot, `boot.scr` and the raw
`bootstate` partition are gone). Partition names keep the shared RAUC slot
names, so `kernel-a`/`kernel-b` are the FAT boot slots and `boot` is the
boot-control partition mounted at `/mnt/boot`.

- One bundle image (`kernel.img`, a boot slot) serves both slots. The bundle's
  `slot-post-install` hook (in `install-check`) mounts the slot just written
  and runs `emonos-cmdline` to set `rauc.slot=`, `root=PARTUUID=` and the
  running system's `systemd.machine_id=`.
- The machine ID lives in each slot's `cmdline.txt` (it was a U-Boot variable).
  `emonos-persist` records it in the booted slot on first boot.
- `emonos-tryboot.service` arms the trial. At shutdown, if RAUC left a pending
  trial for a slot other than the running one, it writes `0 tryboot` to
  `/run/systemd/reboot-param`, so a plain `systemctl reboot` boots the new slot
  once. A reboot from the trial slot is never armed. At boot, a trial that was
  armed but is not the running slot has fallen back and is withdrawn.
- RAUC compatible string is `emonos-rpi4-tryboot-v1`; the layout is not
  OTA-compatible with the U-Boot `bootstate-v2` cards.

## Known limit: hang before userspace

The BCM2835 hardware watchdog is only armed when systemd opens it
(`RuntimeWatchdogSec`), and the firmware does not start it. A hang before
systemd runs is therefore not reset by the watchdog. The Pi kernel fragment
turns the hangs the kernel can detect (soft lockups, hung tasks, oopses) into
panics, and `panic=10` reboots to the committed slot. A hard hang with no kernel
activity at all still needs a power cycle until a kernel patch starts the
watchdog at probe time (untested, not done here).

## Requirements and risks

- **Bootloader EEPROM:** Pi 4 needs a recent EEPROM with `tryboot_a_b` support
  (2022 or later); Pi 5 ships with it. Check `vcgencmd bootloader_version` on
  first boot and warn when too old. Updating the EEPROM is a separate step.
- **Hardware watchdog:** a hung trial slot only falls back if the watchdog
  resets the board, so it must be enabled early (`dtparam=watchdog=on`, systemd
  `RuntimeWatchdogSec`) and `panic=10` set on the kernel command line.
- **Slot size:** each boot partition holds the whole firmware set, so it is
  larger than the old kernel-only slot. Measured sizes feed #65.
- **FAT corruption:** a power cut during the rename can leave a stale
  `autoboot.txt`. The rename is atomic enough on FAT in practice; the bench
  test below checks it. Partition 1 recovery boot is the fallback if it fails.
- **Not testable in CI:** QEMU does not emulate the Pi firmware. The backend is
  unit tested on the host (`tests/test_tryboot_backend.py`); boot behaviour
  needs a Pi 4 and ideally a Pi 5.

## Bench acceptance (for #61/#62)

1. Healthy update: install B, tryboot, B commits, second boot stays on B.
2. Broken app: B boots but health fails, B is marked bad, board falls back to A.
3. Kernel panic and hang in B: automatic return to A without a counter.
4. Power cut during install and during commit: A or B boots, never neither.
5. `systemctl reboot` with `emonos-pending` set: the trial slot boots once and
   returns to the committed slot on the next reboot. A poweroff or a power cut
   before the reboot boots the committed slot and keeps the pending install.
