#!/bin/sh
# Build an EmonOS image from Debian packages with mkosi, reusing the shared
# files in common/. EMONOS_BOARD selects the target:
#   x86-64-vm (default)  VM disk image, slot images and signed RAUC bundle.
#   rpi4                 arm64 root filesystem and boot files only, so far.
#                        Boot partitions, disk image and bundle come later.
#
# Run inside the builder from ci/builder/debian.Dockerfile (via
# `make VARIANT=debian emonos_x86_64_vm` or `emonos_rpi4`, which do this).
# Needs --privileged for mkosi, and the Docker socket to preload the
# application images (x86-64-vm).
#
# Outputs land in output/debian/<board>/images, the same layout as Buildroot.
set -eu
umask 022

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
src=$(CDPATH='' cd -- "$here/.." && pwd)
common=$src/common
ext=$src/buildroot-external # only the board files are used
board=${EMONOS_BOARD:-x86-64-vm}
case $board in
x86-64-vm)
    mkosi_arch=x86-64
    deb_arch=amd64
    board_overlay=$ext/board/pc/x86-64-vm/rootfs-overlay
    ;;
rpi4)
    mkosi_arch=arm64
    deb_arch=arm64
    board_overlay=$ext/board/raspberrypi/rpi4/rootfs-overlay
    ;;
*)
    echo "EMONOS_BOARD must be x86-64-vm or rpi4, got '$board'" >&2
    exit 1
    ;;
esac
out=${EMONOS_DEBIAN_OUTPUT:-$src/output/debian/$board}
images=$out/images
work=$out/work
root=$work/rootfs

# Debian trixie, trixie-updates and trixie-security all come from
# snapshot.debian.org, and Docker's key is pinned by fingerprint. Keep
# DEBIAN_SNAPSHOT equal to the builder image's.
snapshot=${DEBIAN_SNAPSHOT:-20261120T000000Z}
docker_key_fpr=9DC858229FC7DD38854AE2D88D81803C0EBFCD88

export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git -C "$src" log -1 --format=%ct)}
export EMONOS_VERSION=${EMONOS_VERSION:-0.1.0}
export EMONOS_RAUC_KEY_DIR=${EMONOS_RAUC_KEY_DIR:-$src/output/signing}
export EMONOS_VARIANT=debian

mkdir -p "$out"
find "$out" -mindepth 1 -delete
mkdir -p "$work" "$images"
# A checkout may drop the executable bit that mkosi requires on its scripts.
chmod +x "$here/mkosi.postinst.chroot"

# Docker's apt repository. It cannot be snapshotted, so the key fingerprint
# is verified and the package versions float within the stable channel.
sandbox=$work/sandbox
mkdir -p "$sandbox/etc/apt/sources.list.d" "$sandbox/usr/share/keyrings"
curl -fsSL https://download.docker.com/linux/debian/gpg | gpg --dearmor \
    > "$sandbox/usr/share/keyrings/docker.gpg"
gpg --show-keys --with-colons "$sandbox/usr/share/keyrings/docker.gpg" |
    grep -q "^fpr:::::::::$docker_key_fpr:" || {
    echo 'Docker apt key fingerprint mismatch' >&2
    exit 1
}
printf '%s\n' 'Types: deb' 'URIs: https://download.docker.com/linux/debian' \
    'Suites: trixie' 'Components: stable' "Architectures: $deb_arch" \
    'Signed-By: /usr/share/keyrings/docker.gpg' \
    > "$sandbox/etc/apt/sources.list.d/docker.sources"

# Debian's repositories, pinned to the snapshot. mkosi's --mirror only covers
# trixie and trixie-updates: it always takes trixie-security live from
# security.debian.org. When the sandbox tree has an mkosi.sources, mkosi uses
# it instead of writing its own.
keyring=/usr/share/keyrings/debian-archive-keyring.gpg
printf '%s\n' 'Types: deb' \
    "URIs: https://snapshot.debian.org/archive/debian/$snapshot" \
    'Suites: trixie trixie-updates' 'Components: main' "Signed-By: $keyring" '' \
    'Types: deb' \
    "URIs: https://snapshot.debian.org/archive/debian-security/$snapshot" \
    'Suites: trixie-security' 'Components: main' "Signed-By: $keyring" \
    > "$sandbox/etc/apt/sources.list.d/mkosi.sources"

# Modules the initrd needs to mount a slot: squashfs plus the virtio disks the
# VM uses, and the common SATA, NVMe, USB and SD controllers so the same image
# also finds its disk on x86 hardware.
# The Pi's kernel builds the controllers in; only squashfs is a module there.
case $board in
x86-64-vm) initrd_modules=squashfs,virtio_pci,virtio_blk,virtio_scsi,ahci,nvme,sd_mod,usb-storage,uas,xhci_pci,mmc_block,sdhci_pci ;;
rpi4) initrd_modules=squashfs ;;
esac

# Raspberry Pi: Debian has no Pi kernel or firmware, so take Raspberry Pi OS's
# two packages. They are fetched by exact path and checked against the sha256
# in rpi-boot.lock, not added as an apt repository: that repository replaces
# Debian packages and its hooks expect a /boot/firmware mount.
extra_tree=
if test "$board" = rpi4; then
    lock=$here/rpi-boot.lock
    lget() { sed -n "s/^$1=//p" "$lock"; }
    dl=$work/rpi-debs
    mkdir -p "$dl" "$work/kernel-tree" "$work/rpi-firmware"
    for pkg in kernel firmware; do
        path=$(lget "$pkg.path")
        sha=$(lget "$pkg.sha256")
        test -n "$path" && test -n "$sha"
        curl -fsSL -o "$dl/$pkg.deb" "$(lget base_url)/$path"
        echo "$sha  $dl/$pkg.deb" | sha256sum -c - >&2
    done
    dpkg-deb -x "$dl/kernel.deb" "$work/kernel-tree"
    dpkg-deb -x "$dl/firmware.deb" "$work/rpi-firmware"
    extra_tree=--extra-tree=$work/kernel-tree
fi

# 1. Debian packages -> root directory. mkosi writes the kernel next to it as
# rootfs.vmlinuz, and mkosi.postinst.chroot leaves an initrd in /usr/lib/emonos.
# ${extra_tree:+...} expands to nothing for x86-64-vm; the path has no spaces.
# shellcheck disable=SC2086
mkosi -C "$here" --architecture=$mkosi_arch --output-dir="$work" \
    --sandbox-tree="$sandbox" --force $extra_tree \
    --environment=EMONOS_INITRD_MODULES=$initrd_modules build

# Record what was installed. mkosi.postinst.chroot writes the list, because
# mkosi deletes the dpkg database before this point.
cp "$root/usr/lib/emonos/packages.txt" "$images/packages.txt"

# 2. Shared overlay and hooks, as Buildroot's post-build step applies them.
cp -a --remove-destination "$common/app/rootfs-overlay/." \
    "$board_overlay/." "$here/rootfs-overlay/." "$root/"
# fw_env.config is for U-Boot's environment; the Pi's tryboot boot has none.
rm -f "$root/etc/fw_env.config"
if test "$board" = rpi4; then
    # The Buildroot Pi board's tryboot units (arm the trial at reboot, settle
    # a fallen-back trial at boot) are plain systemd and shell, so share them.
    tryboot=$here/../buildroot-external/board/raspberrypi/rpi4/rootfs-overlay
    install -D -m 0755 "$tryboot/usr/libexec/emonos-tryboot" "$root/usr/libexec/emonos-tryboot"
    install -D -m 0644 "$tryboot/etc/systemd/system/emonos-tryboot.service" "$root/etc/systemd/system/emonos-tryboot.service"
    install -D -m 0644 "$tryboot/etc/systemd/system/rauc.service.d/tryboot.conf" "$root/etc/systemd/system/rauc.service.d/tryboot.conf"
fi
# prepare-target.sh reads the architecture from Buildroot's .config.
case $board in
x86-64-vm) printf '%s\n' 'BR2_x86_64=y' > "$work/br2.config" ;;
rpi4) printf '%s\n' 'BR2_aarch64=y' > "$work/br2.config" ;;
esac
BR2_CONFIG=$work/br2.config "$common/ota/prepare-target.sh" "$root"
# Host keys generated while installing openssh-server would be shared by every
# device. Remove them; sshd-keygen creates per-device keys on first boot.
rm -f "$root"/etc/ssh/ssh_host_*
mkdir -p "$root/opt/emonos" "$root/mnt/boot"
cp "$common/app/docker-compose.yml" "$common/app/images.lock" "$root/opt/emonos/"
"$common/app/images-env.sh" "$common/app/images.lock" > "$root/opt/emonos/.env"
systemctl --root="$root" enable systemd-networkd systemd-resolved docker \
    mnt-data.mount var-lib-docker.mount var-lib-containerd.mount var.mount mnt-boot.mount etc-ssh.mount \
    emonos-first-boot.service emonos-preload.service emonos-app.service \
    emonos-persist.service emonos-health.service
if test "$board" = rpi4; then
    systemctl --root="$root" enable emonos-tryboot.service
fi
# Development only: passwordless root, matching the Buildroot variant.
sed -i 's/^root:[^:]*:/root::/' "$root/etc/shadow"

case $board in
rpi4)
    # 3. Boot files, kept out of the root filesystem: on the Pi each boot slot
    # is a FAT partition holding the firmware, kernel, device trees and initrd
    # (step 5 builds those partitions from $work/boot-files).
    boot=$work/boot-files
    ktree=$work/kernel-tree
    fw=$work/rpi-firmware/usr/lib/raspi-firmware
    mkdir -p "$boot/overlays"
    # The firmware loads a gzip-compressed arm64 Image as kernel8.img.
    cp "$ktree"/boot/vmlinuz-* "$boot/kernel8.img"
    mv "$root/usr/lib/emonos/initrd" "$boot/initrd.img"
    cp "$fw/start4.elf" "$fw/fixup4.dat" "$fw/LICENCE.broadcom" "$boot/"
    cp "$ktree"/usr/lib/linux-image-*/broadcom/bcm2711-*.dtb "$boot/"
    cp -r "$ktree"/usr/lib/linux-image-*/overlays/. "$boot/overlays/"
    for f in kernel8.img initrd.img start4.elf fixup4.dat bcm2711-rpi-4-b.dtb overlays/overlay_map.dtb; do
        test -s "$boot/$f" || { echo "boot file $f is missing or empty" >&2; exit 1; }
    done
    # The kernel package leaves the kernel image, its config and the device
    # trees in the root filesystem; they belong in the boot slot only.
    find "$root/boot" "$root"/usr/lib/linux-image-* -mindepth 1 -delete
    # Record the kernel and firmware next to the Debian package list.
    {
        printf 'linux-image=%s\n' "$(sed -n 's/^kernel.version=//p' "$here/rpi-boot.lock")"
        printf 'raspi-firmware=%s\n' "$(sed -n 's/^firmware.version=//p' "$here/rpi-boot.lock")"
    } >> "$images/packages.txt"

    # 4. System slot. Size is reported for #65; the limit matches the slot.
    mksquashfs "$root" "$images/rootfs.squashfs" -noappend -comp zstd \
        -xattrs-exclude '^system\.posix_acl' >/dev/null
    test "$(wc -c < "$images/rootfs.squashfs")" -lt $((512 * 1024 * 1024))
    cp "$images/rootfs.squashfs" "$images/system.img"
    truncate -s 512M "$images/system.img"

    # 5. One FAT image per boot slot, plus the control partition that holds
    # autoboot.txt. Each slot is self-contained and names its own root.
    # (Docs/rpi-tryboot-ab.md).
    for slot in a b; do
        case $slot in
        a) partuuid=8d3d53e3-6d49-4c38-8349-aff6859e82fd volid=454d4f41 ;;
        b) partuuid=a3ec664e-32ce-4665-95ea-7ae90ce9aa20 volid=454d4f42 ;;
        esac
        slotdir=$work/boot-$slot
        mkdir -p "$slotdir"
        cp -a "$boot/." "$slotdir/"
        cp "$here/rpi/config.txt" "$slotdir/config.txt"
        # cgroup_enable: the Pi's device tree disables the memory controller,
        # which Docker needs. panic=10 resets a hung trial so tryboot falls back.
        printf '%s\n' "console=ttyS0,115200 earlycon=bcm2835aux,mmio32,0xfe215040 8250.nr_uarts=1 root=PARTUUID=$partuuid rootfstype=squashfs rootwait=30 ro panic=10 cgroup_enable=memory cgroup_memory=1 rauc.slot=$(echo $slot | tr a-z A-Z) systemd.condition-first-boot=true" \
            > "$slotdir/cmdline.txt"
        find "$slotdir" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
        # 64 MiB: the firmware set is about half that. Fail rather than truncate.
        test "$(du -sb "$slotdir" | cut -f1)" -lt $((56 * 1024 * 1024))
        rm -f "$images/boot-$slot.vfat"
        truncate -s 64M "$images/boot-$slot.vfat"
        mkfs.vfat -F 32 -n "BOOT$(echo $slot | tr a-z A-Z)" -i "$volid" "$images/boot-$slot.vfat" >/dev/null
        mcopy -s -p -m -i "$images/boot-$slot.vfat" "$slotdir"/* ::
    done
    ctl=$work/boot-control
    mkdir -p "$ctl"
    # Factory state: A is committed and no trial is pending.
    printf '%s\n' '[all]' 'tryboot_a_b=1' 'boot_partition=2' '[tryboot]' 'boot_partition=2' > "$ctl/autoboot.txt"
    # Slot B holds a copy of A until the first update; RAUC reports it bad, as
    # the GRUB and U-Boot boot states do.
    : > "$ctl/emonos-bad-B"
    find "$ctl" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
    rm -f "$images/control.vfat"
    truncate -s 16M "$images/control.vfat"
    mkfs.vfat -F 16 -n EMONCTL -i 454d4f43 "$images/control.vfat" >/dev/null
    mcopy -s -p -m -i "$images/control.vfat" "$ctl"/* ::

    # 6. Signed RAUC bundle. Both boot slots are the same FAT image, so the
    # bundle carries slot A's and install-check's post-install hook names the
    # target slot. The system slot is the squashfs as usual.
    cp --sparse=always "$images/boot-a.vfat" "$images/kernel.img"
    HOST_DIR=/usr TARGET_DIR=$root BUILD_DIR=$work BINARIES_DIR=$images \
        "$common/ota/bundle.sh" "$board"
    ;;
x86-64-vm)
    # 3. Kernel slot: kernel plus an initrd, because squashfs is a module here.
    kdir=$work/kernel
    mkdir -p "$kdir"
    cp "$work/rootfs.vmlinuz" "$kdir/bzImage"
    mv "$root/usr/lib/emonos/initrd" "$kdir/initrd"
    # The kernel package also leaves the kernel, its config and a full initrd
    # (built before mkosi.postinst.chroot limits the modules) in /boot; the
    # kernel slot has its own copies.
    find "$root/boot" -mindepth 1 -delete
    mksquashfs "$kdir" "$images/kernel.img" -noappend -comp gzip -all-root >/dev/null
    test "$(wc -c < "$images/kernel.img")" -lt $((32 * 1024 * 1024))
    truncate -s 32M "$images/kernel.img"

    # 4. System slot.
    mksquashfs "$root" "$images/rootfs.squashfs" -noappend -comp zstd \
        -xattrs-exclude '^system\.posix_acl' >/dev/null
    test "$(wc -c < "$images/rootfs.squashfs")" -lt $((512 * 1024 * 1024))
    cp "$images/rootfs.squashfs" "$images/system.img"
    truncate -s 512M "$images/system.img"

    # 5. Signed RAUC bundle.
    HOST_DIR=/usr TARGET_DIR=$root BUILD_DIR=$work BINARIES_DIR=$images \
        "$common/ota/bundle.sh" "$board"

    # 6. Boot partition: Debian's GRUB with EmonOS's module list and A/B script,
    # plus an initrd line per slot.
    efi=$work/efi-part/EFI/BOOT
    mkdir -p "$efi"
    grub-mkimage -O x86_64-efi -p /EFI/BOOT -o "$efi/bootx64.efi" \
        boot linux ext2 fat squash4 part_msdos part_gpt normal efi_gop loadenv \
        test echo serial terminfo
    sed -e 's|^\( *\)linux (hd0,gpt\([24]\))/bzImage .*|& panic=10\n\1initrd (hd0,gpt\2)/initrd|' \
        "$ext/board/pc/x86-64-vm/grub.cfg.in" > "$efi/grub.cfg"
    grub-editenv "$efi/grubenv" create
    grub-editenv "$efi/grubenv" set ORDER='A B' A_OK=1 B_OK=0 A_TRY=0 B_TRY=0
    find "$work/efi-part/EFI" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
    ;;
esac

# 7. Data partition, with the locked application images preloaded as
# common/app/preload-images.sh does for Buildroot.
lock_file=$common/app/images.lock
get() { sed -n "s/^$1=//p" "$lock_file"; }
data=$work/data
mkdir -p "$data/rauc" "$data/preload" "$data/docker" "$data/redis" \
    "$data/emoncms/db" "$data/emoncms/phpfina" "$data/emoncms/phptimeseries"
for slot in kernel.0 rootfs.0 kernel.1 rootfs.1; do
    printf '[slot.%s]\nbundle.compatible=%s\nbundle.version=%s\nstatus=ok\n\n' \
        "$slot" "$(cat "$root/usr/lib/emonos/compatible")" "$EMONOS_VERSION"
done > "$data/rauc/central.raucs"
set --
for service in web db redis mqtt; do
    source=$(get "$service.source")
    tag=$(get "$service.local_tag")
    test -n "$source" && test -n "$tag"
    docker image rm "$source" >/dev/null 2>&1 || true
    docker pull --platform "linux/$deb_arch" "$source" >/dev/null
    docker tag "$source" "$tag"
    set -- "$@" "$tag"
done
docker save -o "$data/preload/images.raw.tar" "$@"
python3 "$common/app/canonicalize-docker-archive.py" \
    "$data/preload/images.raw.tar" "$data/preload/images.tar" "$SOURCE_DATE_EPOCH"
rm -f "$data/preload/images.raw.tar"
sha256sum "$data/preload/images.tar" | awk '{print $1}' > "$data/preload/images.tar.sha256"
find "$data" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"
truncate -s 6G "$images/data.ext4"
E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" mkfs.ext4 -q -F -L emonos-data \
    -U 8b3f7261-7995-4eac-b12e-8e7356827661 \
    -E root_owner=0:0,hash_seed=8b3f7261-7995-4eac-b12e-8e7356827661,lazy_itable_init=0,lazy_journal_init=0 \
    -d "$data" "$images/data.ext4"

# 8. Disk image, using genimage.
case $board in
rpi4)
    genimage --rootpath "$(mktemp -d)" --tmppath "$work/genimage.tmp" \
        --inputpath "$images" --outputpath "$images" --config "$here/rpi/genimage.cfg"
    ;;
x86-64-vm)
    # The shared genimage recipes, unchanged.
    truncate -s 8M "$images/bootstate.img"
    cp -a "$work/efi-part" "$images/efi-part"
    cp /usr/share/ovmf/OVMF.fd "$images/OVMF.fd"
    {
        cat "$ext/board/pc/x86-64-vm/genimage.cfg.in"
        cat "$common/genimage/partitions-os.cfg.in"
        printf '}\n'
    } > "$work/genimage.cfg"
    genimage --rootpath "$(mktemp -d)" --tmppath "$work/genimage.tmp" \
        --inputpath "$images" --outputpath "$images" --config "$work/genimage.cfg"
    ;;
esac
echo "built $images/emonos-$board.img" >&2
