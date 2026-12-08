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
   The factory `autoboot.txt` commits slot A. The recipe is `debian/rpi/genimage.cfg`.
   Output: `emonos-rpi4.img`. The first thing to flash and boot; A/B updates
   are not wired yet. Known gaps for the bench: the machine ID is not fed back
   into the command line (every boot is a first boot), and the memory cgroup
   arguments in `cmdline.txt` are untested.
3. **RAUC wiring.** `bootloader=custom` with `common/ota/rauc-tryboot-backend`,
   FAT boot-slot bundle images, the `reboot '0 tryboot'` wrapper, and clearing
   a stale pending flag after power loss.
4. **Size report and bench.** Slot size with the full Beta package set (#65).
   Tests T2 to T8 run on Jeremy's Pi bench; CI covers build and host tests only.

## Open points

- The Pi OS kernel builds MMC, ext4, vfat, xHCI and the watchdog in, but
  squashfs and overlayfs are modules, so the boot slot has an initramfs holding
  `squashfs` (answered in slice 1).
- `prepare-target.sh` still selects the U-Boot RAUC backend for aarch64; slice 3
  switches it to the tryboot backend.
- Docker preload for arm64 needs `--platform linux/arm64` pulls; the native
  arm64 runner makes that fast (slice 2).
