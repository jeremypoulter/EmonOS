# Debian Pi 4 variant (#61)

Plan for the Debian image on Raspberry Pi 4, stacked on the tryboot design
(#62, `Docs/rpi-tryboot-ab.md`) and the x86 variant (#60).

## Slices (one PR each, in order)

1. **arm64 root filesystem (done).** `EMONOS_BOARD=rpi4 debian/build.sh` (or
   `make VARIANT=debian emonos_rpi4`) runs mkosi with `--architecture=arm64`
   on a native arm64 CI runner. The Pi kernel and `raspi-firmware` come from
   Raspberry Pi OS as two `.deb` files pinned by sha256 in
   `debian/rpi-boot.lock`, not as an apt repository (that repository overrides
   Debian packages and its hooks expect a `/boot/firmware` mount). The shared
   overlay and the Pi board overlay (minus U-Boot's `fw_env.config`) apply.
   Output: `rootfs.squashfs` and `boot-files/` (`kernel8.img`, `initrd.img`,
   `start4.elf`, `fixup4.dat`, `bcm2711-*.dtb`, `overlays/`). Nothing boots yet.
2. **Boot slots and disk image (done).** GPT layout from the tryboot note:
   `boot` (control, FAT16, `autoboot.txt` only), `kernel-a`/`kernel-b` (FAT32,
   64 MiB each: firmware, kernel, DTBs, overlays, initrd, `config.txt` and a
   `cmdline.txt` naming the slot and its root `PARTUUID`), `system-a`/`system-b`
   (512 MiB squashfs) and `data` (6 GiB ext4 with the preloaded containers).
   The factory `autoboot.txt` commits slot A. The recipe is `common/genimage/rpi4-disk.cfg.in` (shared with the Buildroot Pi board).
   Output: `emonos-rpi4.img`. Known gap for the bench: the memory cgroup
   arguments in `cmdline.txt` are untested.
3. **RAUC wiring (done).** `bootloader=custom` with
   `common/ota/rauc-tryboot-backend` (compatible `emonos-debian-rpi4-tryboot-v1`),
   the Pi bundle (boot slot FAT image plus rootfs squashfs) with a
   `post-install` hook naming each slot (`emonos-cmdline`), and the
   `emonos-tryboot` service shared with the Buildroot Pi image. See `Docs/rpi-tryboot-ab.md`. Unit tests run
   on the host; behaviour on the Pi is bench work.
4. **Size report and bench.** First measurement (CI, 2026-12-08, current
   package set without the Beta modules): `rootfs.squashfs` is 156 MiB (zstd) in
   a 512 MiB slot. The boot slot images are 64 MiB each; the build fails if the
   firmware set exceeds 56 MiB. Slot size with the full Beta package set (#65).
   Tests T2 to T8 run on Jeremy's Pi bench; CI covers build and host tests only.

## Open points

- The Pi OS kernel builds MMC, ext4, vfat, xHCI and the watchdog in, but
  squashfs and overlayfs are modules, so the boot slot has an initramfs holding
  `squashfs` (answered in slice 1).
- Docker preload for arm64 needs `--platform linux/arm64` pulls; the native
  arm64 runner makes that fast (slice 2).
