# Debian variant (x86-64 VM)

Built with `make VARIANT=debian emonos_x86_64_vm` (mkosi in the
`ci/builder/debian.Dockerfile` builder). It reuses `common/` for the app stack,
OTA scripts and genimage recipes. The recipe started from ramcq's mkosi gist.

## Pinned sources

- **Debian packages** come from `snapshot.debian.org` at `DEBIAN_SNAPSHOT`
  (set in `build.sh` and the builder image; keep the two equal).
- **Docker** comes from Docker's own apt repository, which has no snapshots.
  The signing key is checked against a pinned fingerprint, and `docker-ce`,
  `docker-ce-cli` and `docker-compose-plugin` are pinned to exact versions in
  `mkosi.conf`. `containerd.io` still floats: every build writes
  `images/packages.txt`, so pin it from a known-good build's list. Docker's
  repository keeps old versions, so a pin fails loudly if one is withdrawn.
- A fully offline build needs a local mirror of these two sources. That is
  not done yet and is tracked by the dependency-management issues.

## RAUC 1.13

Debian trixie ships RAUC 1.13, but the shared manifest asks for a newer RAUC
(`min-rauc-version`) and a `type=raw` slot. `build.sh` therefore builds the
bundle from a *copy* of the manifest with those two lines removed. The shared
manifest and the Buildroot variant are unchanged. When Debian ships a RAUC that
meets the manifest, delete that step.

## Differences from Buildroot

- RAUC compatible string is `emonos-debian-<board>`, so bundles cannot cross.
- `/var` is a tmpfs, so `/var/lib/docker` and `/var/lib/containerd` are bind
  mounted from the data partition, and `DOCKER_HOST` points at `/run/docker.sock`.
- The kernel slot carries an initrd (squashfs is a module). An unbootable slot
  panics and reboots from the initrd, and `panic=10` is set for kernel panics,
  so the bootloader can fall back.

## Known gaps

- `mkosi --mirror` (25.3) moves only the main and updates archives to the
  snapshot. The security archive still uses the live URL, so two builds from
  the same snapshot can differ in security-fixed packages. Fixing it needs
  either a snapshot of `debian-security` wired in through mkosi, or a local
  mirror; it belongs with the offline-build work.
