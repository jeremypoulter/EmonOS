# Build structure: what is shared and what is not

EmonOS builds the same image two ways: Buildroot (`buildroot-external/`) and
Debian with mkosi (`debian/`). Everything that is not "how the root filesystem
and kernel are produced" lives in `common/` and is called by both.

| Step | Shared script or file | Buildroot calls it from | Debian calls it from |
|---|---|---|---|
| App stack into the target (compose, lock, `.env`) | `common/app/install-app.sh` | `common/app/preload-images.sh` | `debian/build.sh` |
| Enable EmonOS units | `common/app/rootfs-overlay/usr/lib/systemd/system-preset/10-emonos.preset` | `common/app/enable-units.sh` (no host systemctl) | `systemctl preset-all` |
| Pi tryboot units | `common/rpi/rootfs-overlay/` | `BR2_ROOTFS_OVERLAY` | `debian/build.sh` overlay copy |
| System and kernel slot images | `common/image/make-slot-images.sh` | `common/genimage/prepare-images.sh` | `debian/build.sh` |
| Data image (RAUC state, preloaded containers, Pi shrink) | `common/image/make-data-image.sh` | `common/app/preload-images.sh` | `debian/build.sh` |
| Pi boot images (control, boot A/B, cmdline) | `common/image/rpi-boot-images.sh` | `rpi4/post-image.sh` | `debian/build.sh` |
| Pi disk recipe | `common/genimage/rpi4-disk.cfg.in` (table type from the board `meta`) | `rpi4/post-image.sh` | `debian/build.sh` |
| x86 GRUB A/B state | `common/image/grub-env.sh` | `x86-64-vm/post-image.sh` | `debian/build.sh` |
| RAUC bundle, target config | `common/ota/` | post-image / post-build | `debian/build.sh` |
| CI disk gate and build evidence | `.github/actions/check-disk-space`, `ci/record-build-evidence.sh` | `build-buildroot.yml` | `build-debian.yml` |

## What stays different

The kernel and its configuration, the initrd (Debian needs one), the package
set and SBOM, the Pi boot payload (`Image` vs `kernel8.img`, and each variant's
`config.txt`), and the builder images.

## Adding a board

Put the board's facts in its `meta` (`PARTITION_TABLE_TYPE`, boot size, kernel
file) and its boot payload and `config.txt` in the variant's build. A board that
boots through U-Boot and needs a hybrid MBR sets `PARTITION_TABLE_TYPE=hybrid`.

## Factory application image store (#97)

`common/image/make-data-image.sh` ships the application images already
unpacked in `/docker` on the data image, plus `.preload.done` and
`preload/store.manifest`, so the first boot does not `docker load`.

- `build-docker-store.sh` loads the locked images (the canonicalised archive)
  into a private dockerd, a pinned static Docker bundle (`docker-engine.lock`,
  installed at `/opt/docker-engine` by both builder Dockerfiles), using the
  classic overlay2 store. The device's `daemon.json` deliberately does not pin a
  store: Docker keeps overlay2 where `overlay2/` is populated (factory image)
  and the containerd store where it is empty (a device updated from an older
  image), so OTA updates and rollback keep seeing their own images.
  The bundle's major.minor must equal the Docker in the image
  (`TARGET_DOCKER_VERSION`, from Buildroot's `docker-engine-<ver>` build
  directory or Debian's recorded `docker-ce` version).
- `normalize-docker-store.py` makes the result reproducible: it deletes daemon
  state (engine ID, BoltDB files, build cache, network state), renames each
  layer after its chain ID and rewrites the links, and fixes timestamps.
- Whiteouts (character devices) and opaque directories (`trusted.overlay.*`
  xattrs) need real root, so the script runs in a RAM-backed tmpfs as root. On
  the non-root Buildroot builder it re-runs itself in a privileged sibling of
  the builder container (`--volumes-from`), then hands the output back.
  `EMONOS_PRELOAD=archive` keeps the old `images.tar` and needs no root.
- Layer files keep their archive mtimes (times later than `SOURCE_DATE_EPOCH` are clamped). Reproducible `mke2fs -d` output needs e2fsprogs 1.47.1 or newer, which clamps
  inode ctimes to `SOURCE_DATE_EPOCH` (Buildroot builds 1.47.4, Debian trixie
  ships 1.47.2).
- On first boot `emonos-preload` checks the image IDs of the four tags against
  `store.manifest`, once. The old archive checksum is gone: it never
  authenticated anything and the archive no longer exists.
