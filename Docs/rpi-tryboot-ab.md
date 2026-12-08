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

## Reboot into the trial

After an install, `emonos-reboot` (Debian Pi image) runs
`systemctl reboot --reboot-argument='0 tryboot'` when `emonos-pending` exists,
and a plain reboot otherwise. A plain reboot while a trial is pending boots the
committed slot; `emonos-tryboot-reconcile.service` then runs early in every
boot, sees the booted slot is the committed one, marks the trial slot bad and
clears the flag (`rauc-tryboot-backend reconcile`). The same path handles a
trial that panicked and fell back.

## Slot identity

Both boot slots hold the same FAT image, so a bundle carries one `kernel.img`.
The bundle's `post-install` hook (`common/ota/install-check`) rewrites
`rauc.slot=` and `root=PARTUUID=` in the freshly written slot's `cmdline.txt`
and copies in the device's machine ID. `emonos-persist` keeps that ID in
`/mnt/boot/machine-id` and in the booted slot's `cmdline.txt`, replacing the
GRUB/U-Boot environment the other boards use. A power cut between the image
write and the hook leaves a slot with the wrong root, but RAUC has not made it
primary yet, so the committed slot still boots.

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
5. Plain reboot with `emonos-pending` set: committed slot boots.
