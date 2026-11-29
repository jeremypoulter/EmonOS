# Debian variant (x86-64 VM)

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
  `mkosi.conf`. `containerd.io` still floats: every build writes
  `images/packages.txt`, so pin it from a known-good build's list. Docker's
  repository keeps old versions, so a pin fails loudly if one is withdrawn.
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
- The kernel slot carries an initrd (squashfs is a module). `panic=10` is set
  on the kernel command line, so both a kernel panic and an unbootable slot
  (initramfs-tools honours `panic=`) reboot and the bootloader can fall back.

