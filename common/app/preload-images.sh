#!/bin/sh
# Buildroot post-build hook: save locked target images into the data image.
set -eu
umask 022

target_dir=${1:?Buildroot did not pass TARGET_DIR}
: "${SOURCE_DATE_EPOCH:?set a deterministic SOURCE_DATE_EPOCH (the top-level Makefile does this)}"
external_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
lock_file="$external_dir/app/images.lock"
data_stage="$BUILD_DIR/emonos-data"
data_image="$BINARIES_DIR/data.ext4"

# Incremental Buildroot output retains files produced by earlier post-build
# hooks. Do not accidentally put the old archive back into a system slot.
rm -f "$target_dir/opt/emonos/preload/images.tar" \
    "$target_dir/opt/emonos/preload/images.tar.sha256"

if grep -qx 'BR2_aarch64=y' "$BR2_CONFIG"; then
    platform=linux/arm64
elif grep -qx 'BR2_x86_64=y' "$BR2_CONFIG"; then
    platform=linux/amd64
else
    echo "unsupported EmonOS preload architecture" >&2
    exit 1
fi

command -v docker >/dev/null || {
    echo "Docker is required on the build host to preload application images" >&2
    exit 1
}
test -x "$HOST_DIR/sbin/mkfs.ext4" || {
    echo "host-e2fsprogs must be selected for the data partition image" >&2
    exit 1
}

get() {
    sed -n "s/^$1=//p" "$lock_file"
}

rm -rf "$data_stage"
mkdir -p "$data_stage/preload" "$data_stage/docker" \
    "$data_stage/emoncms/db" "$data_stage/emoncms/phpfina" \
    "$data_stage/emoncms/phptimeseries" "$data_stage/redis"
mkdir -p "$data_stage/rauc"
for slot in kernel.0 rootfs.0 kernel.1 rootfs.1; do
    printf '[slot.%s]\nbundle.compatible=%s\nbundle.version=%s\nstatus=ok\n\n' \
        "$slot" "$(cat "$target_dir/usr/lib/emonos/compatible")" \
        "$(cat "$target_dir/usr/lib/emonos/version")"
done > "$data_stage/rauc/central.raucs"
cp "$external_dir/app/docker-compose.yml" "$target_dir/opt/emonos/docker-compose.yml"
cp "$lock_file" "$target_dir/opt/emonos/images.lock"
"$external_dir/app/images-env.sh" "$lock_file" > "$target_dir/opt/emonos/.env"
mkdir -p "$target_dir/etc/systemd/system/multi-user.target.wants"
mkdir -p "$target_dir/etc/systemd/system/local-fs.target.wants"
mkdir -p "$target_dir/mnt/boot"
rm -f "$target_dir/mnt/boot/.keep" # stale from earlier incremental builds
ln -sf ../mnt-data.mount "$target_dir/etc/systemd/system/local-fs.target.wants/mnt-data.mount"
ln -sf ../var-lib-docker.mount "$target_dir/etc/systemd/system/local-fs.target.wants/var-lib-docker.mount"
ln -sf ../var-lib-containerd.mount "$target_dir/etc/systemd/system/local-fs.target.wants/var-lib-containerd.mount"
ln -sf ../var.mount "$target_dir/etc/systemd/system/local-fs.target.wants/var.mount"
ln -sf ../emonos-first-boot.service "$target_dir/etc/systemd/system/local-fs.target.wants/emonos-first-boot.service"
ln -sf ../etc-ssh.mount "$target_dir/etc/systemd/system/multi-user.target.wants/etc-ssh.mount"
ln -sf ../emonos-preload.service "$target_dir/etc/systemd/system/multi-user.target.wants/emonos-preload.service"
ln -sf ../emonos-app.service "$target_dir/etc/systemd/system/multi-user.target.wants/emonos-app.service"
ln -sf ../emonos-persist.service "$target_dir/etc/systemd/system/multi-user.target.wants/emonos-persist.service"
ln -sf ../emonos-health.service "$target_dir/etc/systemd/system/multi-user.target.wants/emonos-health.service"
ln -sf ../mnt-boot.mount "$target_dir/etc/systemd/system/local-fs.target.wants/mnt-boot.mount"
set --
for service in web db redis mqtt; do
    source=$(get "$service.source")
    tag=$(get "$service.local_tag")
    test -n "$source" && test -n "$tag"
    # Docker's classic image store cannot hold both child platforms under one
    # multi-platform index digest. Remove just this reference before selecting
    # the target child; other local tags remain available to docker save.
    docker image rm "$source" >/dev/null 2>&1 || true
    docker pull --platform "$platform" "$source" >/dev/null
    docker tag "$source" "$tag"
    set -- "$@" "$tag"
done

archive="$data_stage/preload/images.tar"
raw_archive="$data_stage/preload/images.raw.tar"
docker save -o "$raw_archive" "$@"
python3 "$external_dir/app/canonicalize-docker-archive.py" \
    "$raw_archive" "$archive" "$SOURCE_DATE_EPOCH"
rm -f "$raw_archive"
sha256sum "$archive" | awk '{print $1}' > "$archive.sha256"

# mke2fs copies inode timestamps from the staging tree. Keep the whole tree
# at the pinned source epoch, including the generated Docker archive.
find "$data_stage" -depth -print0 | xargs -0 -r touch -h -d "@$SOURCE_DATE_EPOCH"

# The data partition is final and systemd-repart grows it before Docker starts.
# Keep the x86 VM fixture at 6 GiB for its direct/snapshot development path.
# On the Pi, mirror HAOS: create/populate the same staged tree, then shrink the
# ext4 image to its minimum before genimage. A card-sized data filesystem is
# recovered at first boot, after partition growth and before the preload unit.
rm -f "$data_image"
truncate -s 6G "$data_image"
# The stage is owned by the build user. fakeroot makes the ext4 inode owners
# root on every host without chowning the actual host files. Use Buildroot's
# pinned mke2fs and libraries rather than the runner's mutable system copy.
# shellcheck disable=SC2016 # Positional arguments expand in the inner sh.
E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$HOST_DIR/bin/fakeroot" -- sh -c '
    chown -R 0:0 "$1"
    exec "$3" -q -F -L emonos-data \
        -U 8b3f7261-7995-4eac-b12e-8e7356827661 \
        -E hash_seed=8b3f7261-7995-4eac-b12e-8e7356827661,lazy_itable_init=0,lazy_journal_init=0 \
        -d "$1" "$2"
' sh "$data_stage" "$data_image" "$HOST_DIR/sbin/mkfs.ext4"

if [ "$platform" = linux/arm64 ]; then
    # HAOS-style factory image compaction: all staged files are already in the
    # ext4 filesystem, so check and shrink it before genimage embeds the final
    # data partition. On the Pi, systemd-repart and growfs expand this last
    # partition to the card during first boot, before Docker/preload mounts it.
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$HOST_DIR/sbin/e2fsck" -f -y "$data_image"
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" "$HOST_DIR/sbin/resize2fs" -M "$data_image"
    block_count=$("$HOST_DIR/sbin/dumpe2fs" -h "$data_image" 2>/dev/null |
        awk '/^Block count:/{print $3}')
    block_size=$("$HOST_DIR/sbin/dumpe2fs" -h "$data_image" 2>/dev/null |
        awk '/^Block size:/{print $3}')
    test -n "$block_count" && test -n "$block_size"
    data_bytes=$((block_count * block_size))
    test "$data_bytes" -gt 0
    test "$data_bytes" -lt $((3 * 1024 * 1024 * 1024)) || {
        echo "Shrunk Pi data image is unexpectedly large: $data_bytes bytes" >&2
        exit 1
    }
    check_time=$(date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M%S)
    E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" \
        "$HOST_DIR/sbin/tune2fs" -T "$check_time" "$data_image"
    truncate -s "$data_bytes" "$data_image"
fi
