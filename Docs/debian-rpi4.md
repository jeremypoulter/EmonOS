# Debian Pi 4 variant (#61)

Plan for the Debian image on Raspberry Pi 4, stacked on the tryboot design
(#62, `Docs/rpi-tryboot-ab.md`) and the x86 variant (#60).

## Slices (one PR each, in order)

1. **arm64 root filesystem.** `debian/build.sh` gains `BOARD=rpi4`: mkosi with
   `--architecture=arm64` (QEMU user emulation in the builder), Raspberry Pi OS
   `raspi-firmware`, kernel and DTB packages from archive.raspberrypi.com
   (key fingerprint pinned like Docker's), and the shared overlay plus
   `buildroot-external/board/raspberrypi/rpi4` files that still apply.
   Output: `rootfs.squashfs`. CI builds it; nothing boots yet.
2. **Boot slots and disk image.** Partition layout from the tryboot note:
   control, boot-A, boot-B (FAT, each with firmware, kernel, DTBs, initrd and
   `cmdline.txt` carrying `rauc.slot=`), system-A/B, data. New genimage recipe
   and `autoboot.txt` for the factory state.
3. **RAUC wiring.** `bootloader=custom` with `common/ota/rauc-tryboot-backend`,
   FAT boot-slot bundle images, the `reboot '0 tryboot'` wrapper, and clearing
   a stale pending flag after power loss.
4. **Size report and bench.** Slot size with the full Beta package set (#65).
   Tests T2 to T8 run on Jeremy's Pi bench; CI covers build and host tests only.

## Open points

- Initrd is needed because squashfs and overlay support must load before the
  root mounts, unless the Pi OS kernel builds them in. Check in slice 1.
- Docker preload for arm64 needs `--platform linux/arm64` pulls and QEMU, or a
  native arm64 runner, which is much faster.
