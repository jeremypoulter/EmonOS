#!/bin/sh
# Runs on the target. Same commands on both variants.
export LC_ALL=C
export PATH=$PATH:/usr/sbin:/sbin
sec() { echo; echo "=== $1"; }

disk=$(for e in /sys/class/block/*/uevent; do grep -qx PARTNAME=data "$e" && basename "$(dirname "$(readlink -f "${e%/uevent}")")"; done)
snap() {
    head -1 /proc/stat
    awk -v d="$disk" '$3==d {print "disk", $4, $6, $8, $10}' /proc/diskstats
    cut -d' ' -f1 /proc/uptime
    grep -E '^(ctxt|intr|processes) ' /proc/stat | cut -c1-40
}
# 60 s passive window first, before this script's own work disturbs it.
sleep 5
sec window_start; snap
sec window_meminfo_start; grep -E 'MemAvailable|MemFree' /proc/meminfo
sleep 60
sec window_end; snap

sec loadavg; cat /proc/loadavg
sec meminfo; cat /proc/meminfo
sec free; free -m
sec nproc; nproc
sec process_count; ls -d /proc/[0-9]* | wc -l
sec userspace_process_count
n=0; for p in /proc/[0-9]*; do [ -n "$(tr -d '\0' 2>/dev/null <"$p/cmdline")" ] && n=$((n+1)); done; echo $n
sec thread_count; ls -d /proc/[0-9]*/task/* | wc -l
sec processes_kb_pss_rss_name
for p in /proc/[0-9]*; do
    rss=$(awk '/^VmRSS/{print $2}' "$p/status" 2>/dev/null)
    [ -n "$rss" ] || continue
    pss=$(awk '/^Pss:/{print $2}' "$p/smaps_rollup" 2>/dev/null)
    echo "${pss:-0} $rss ${p#/proc/} $(tr '\0' ' ' <"$p/cmdline" 2>/dev/null | cut -c1-100)"
done | sort -rn
sec cgroup_memory
cat /sys/fs/cgroup/cgroup.controllers
for g in /sys/fs/cgroup/system.slice /sys/fs/cgroup/system.slice/*.service /sys/fs/cgroup/system.slice/docker-*.scope; do
    [ -r "$g/memory.current" ] && echo "$(cat "$g/memory.current") ${g##*/}"
done
sec docker_stats; docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}} pids={{.PIDs}}'
sec docker_ps; docker ps --format '{{.Names}} {{.Status}}'
sec docker_images; docker images
sec docker_df; docker system df
sec docker_info; docker info 2>/dev/null | grep -E 'Server Version|Storage Driver|driver-type|Cgroup|Docker Root'
sec versions; uname -a; cat /etc/os-release; docker version --format 'docker {{.Server.Version}}'; containerd --version; runc --version | head -1; docker compose version; systemctl --version | head -1; rauc --version
sec cmdline; cat /proc/cmdline
sec modules; wc -l </proc/modules
sec services_running; systemctl list-units --type=service --state=running --no-pager --no-legend --plain
sec failed; systemctl --failed --no-pager --no-legend --plain
sec systemd_analyze; systemd-analyze time
sec df; df -B1
sec df_h; df -h
sec mounts; cat /proc/mounts | grep -v -E 'overlay2|netns|containerd/io'
sec partitions
for e in /sys/class/block/*/; do
    e=${e%/}; b=${e##*/}
    case $b in loop*|ram*|zram*) continue;; esac
    echo "$b start=$(cat "$e/start" 2>/dev/null) bytes=$(($(cat "$e/size")*512)) $(grep PARTNAME "$e/uevent")"
done
sec data_usage; du -sk /mnt/data/* 2>/dev/null
sec rootfs_du
du -xsk / 2>/dev/null
du -xk /usr 2>/dev/null | sort -rn | head -40
sec python
du -sk /usr/lib/python3* /usr/local/lib/python3* 2>/dev/null
ls -lL /usr/bin/python3* 2>/dev/null
command -v python3 || echo "no python3"
ls /usr/lib/libpython* /usr/lib/*/libpython* 2>/dev/null | xargs -r du -kL
sec rauc_status; rauc status --detailed
sec version; cat /usr/lib/emonos/version
sec swap; cat /proc/swaps
sec journal; journalctl --disk-usage
sec warnings; journalctl -b -p err --no-pager | tail -40
