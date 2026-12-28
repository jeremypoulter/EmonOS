#!/bin/bash
# usage: facts.sh <target>  ; writes <target>/image-facts.txt
R=${EMONOS_COMPARE_DIR:?set EMONOS_COMPARE_DIR}; t=$1; a=$R/art/$t; o=$R/$t/image-facts.txt
case $t in pi4-buildroot) img=$a/images/emonos-rpi4.img; sq=$a/images/system.img; rauc=$a/images/emonos-rpi4.raucb; kern=$a/images/kernel.img; pt=$R/ev/evid-br-pi/partitions.sfdisk;;
 pi4-debian) img=$a/emonos-rpi4.img.zst; sq=$a/rootfs.squashfs; rauc=$a/emonos-rpi4.raucb; kern=; pt=$a/partitions.sfdisk;;
 x86-*) img=$a/images/emonos-x86-64-vm.img; sq=$a/images/system.img; rauc=$a/images/emonos-x86-64-vm.raucb; kern=$a/images/kernel.img; pt=$R/ev/$( [ $t = x86-buildroot ] && echo evid-br-x86 || echo evid-deb-x86)/partitions.sfdisk;; esac
{
echo "artifact_zip_bytes $(stat -c %s $R/dl/$( case $t in pi4-buildroot) echo br-rpi4;; pi4-debian) echo deb-rpi4;; x86-buildroot) echo br-x86;; x86-debian) echo deb-x86;; esac).zip)"
case $img in *.zst) echo "img_zstd_bytes(CI) $(stat -c %s $img)"; zstd -l $img | tail -2; echo "img_apparent_bytes $(zstd -l -v $img | awk '/Decompressed Size/{print $(NF-1)}' | head -1)";;
 *) echo "img_apparent_bytes $(stat -c %s $img)"; echo "img_allocated_bytes $(du -B1 $img | cut -f1)"; echo "img_zstd3_bytes $(zstd -3 -T4 -c $img | wc -c)";; esac
echo "raucb_bytes $(stat -c %s $rauc)"
echo "system_img_file_bytes $(stat -c %s $sq)"; echo "rootfs_squashfs_bytes $(unsquashfs -s $sq | sed -n "s/^Filesystem size \([0-9]*\) bytes.*/\1/p")"; echo "slot_partition_bytes 536870912"
[ -n "$kern" ] && echo "kernel_img_used_bytes $(stat -c %s $kern)"
echo "--- squashfs"; unsquashfs -s $sq | head -8
echo "rootfs_used_uncompressed_MB $(du -sm --apparent-size $R/rootfs/$t | cut -f1)"
echo "rootfs_used_uncompressed_bytes $(du -sb $R/rootfs/$t | cut -f1)"
echo "--- partitions"; grep -E 'name=|first-lba|last-lba' $pt
echo "--- top-level du (MB)"; du -sm --apparent-size $R/rootfs/$t/usr/* $R/rootfs/$t/lib/modules 2>/dev/null | sort -rn | head -8
echo "--- python"; du -sm $R/rootfs/$t/usr/lib/python3* $R/rootfs/$t/usr/lib/libpython* 2>/dev/null; ls -l $R/rootfs/$t/usr/bin/python3* | head -5; du -sh --apparent-size $R/rootfs/$t/usr/lib/libpython3*.so* 2>/dev/null; find $R/rootfs/$t -name '*.py' | wc -l; find $R/rootfs/$t -name '*.pyc' | wc -l
} > $o 2>&1
