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
