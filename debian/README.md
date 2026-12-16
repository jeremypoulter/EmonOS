# Debian variant (x86-64 VM, Raspberry Pi 4 in progress)

Built with `make VARIANT=debian emonos_x86_64_vm` (mkosi in the
`ci/builder/debian.Dockerfile` builder). It reuses `common/` for the app stack,
OTA scripts and genimage recipes. The recipe started from ramcq's mkosi gist.

## Pinned sources

- **Debian packages** come from `snapshot.debian.org` at `DEBIAN_SNAPSHOT`
  (set in `build.sh` and the builder image; keep the two equal). This covers
  `trixie`, `trixie-updates` and `trixie-security`. `build.sh` writes the
  sources itself, because mkosi's `--mirror` leaves `trixie-security` live.
- **Docker** comes from Docker's own apt repository, which has no snapshots.
  The signing key is checked against a pinned fingerprint, and `docker-ce`,
  `docker-ce-cli` and `docker-compose-plugin` are pinned to exact versions in
  `mkosi.conf`, as is `containerd.io`. To update them, take the new versions
  from a known-good build's `images/packages.txt`. Docker's
  repository keeps old versions, so a pin fails loudly if one is withdrawn.
- **mkosi** is installed in the builder image from the same snapshot, so its
  version moves only when `DEBIAN_SNAPSHOT` does (weekly bump PR,
  `debian-snapshot-bump.yml`).
- **Raspberry Pi kernel and firmware** are pinned by exact path and sha256 in
  `rpi-boot.lock`, refreshed weekly by `rpi-boot-bump.yml`.
- **Scheduled scan**: `os-scan.yml` builds the rpi4 image weekly, makes a
  CycloneDX SBOM from its `packages.txt` (`ci/packages-to-sbom.py`) and scans it
  with Trivy. Fixable HIGH/CRITICAL findings fail the run. It does not yet
  cover the Pi kernel, the application images or the Buildroot variant.
- A fully offline build needs a local mirror of these two sources. That is
  not done yet and is tracked by the dependency-management issues.

## RAUC 1.13

Debian trixie ships RAUC 1.13. The shared manifest works with it and with
Buildroot's 1.15: it doesn't set `min-rauc-version`, and leaves out `type=raw`,
which 1.13 rejects and both versions infer from the `.img` file names.

## Differences from Buildroot

- RAUC compatible string is `emonos-debian-<board>`, so bundles cannot cross.
- `/var` is a tmpfs, so `/var/lib/docker` and `/var/lib/containerd` are bind
  mounted from the data partition, and `DOCKER_HOST` points at `/run/docker.sock`.
- Units are enabled by systemd presets (`rootfs-overlay/usr/lib/systemd/system-preset/`):
  EmonOS's own and those in Debian's `90-systemd.preset`, and nothing else.
  To enable another unit, add it to `10-emonos.preset`.
- The x86-64 VM uses Debian's cloud kernel (`linux-image-cloud-amd64`), which
  has no USB or SD drivers, so the image boots in a VM but not on hardware.
- The kernel slot carries an initrd (squashfs is a module). `panic=10` is set
  on the kernel command line, so both a kernel panic and an unbootable slot
  (initramfs-tools honours `panic=`) reboot and the bootloader can fall back.

## Raspberry Pi 4 (work in progress, #61)

`make VARIANT=debian emonos_rpi4` builds a flashable disk image
(`images/emonos-rpi4.img`). A/B updates, the RAUC bundle and tests are not
wired yet; see `Docs/debian-rpi4.md` for the remaining slices.

- Build it on an arm64 host (CI uses `ubuntu-24.04-arm`); the builder image
  and mkosi run natively there.
- The kernel and firmware are Raspberry Pi OS packages named in
  `rpi-boot.lock` with their sha256. To update, copy the new `Filename` and
  `SHA256` from the archive's `Packages` file.
