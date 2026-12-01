#!/bin/sh
# Issue #103 probe: guest-side sampler. Writes to the virtio-serial port named
# org.emonos.probe (falls back to /run/probe.log). Uses shell builtins where it
# can so that sampling a slow guest does not itself fork hundreds of processes.
mode=${1:-full}
out=/run/probe.log
for d in /sys/class/virtio-ports/*; do
    read -r name < "$d/name" 2>/dev/null || continue
    [ "$name" = org.emonos.probe ] && out=/dev/${d##*/}
done
exec > "$out" 2>&1

uptime_now() { read -r up _ < /proc/uptime; echo "$up"; }

bench() {
    t0=$(uptime_now)
    "$@" > /dev/null 2>&1
    t1=$(uptime_now)
    echo "$t0 $t1"
}

tasks() {
    for t in /proc/[0-9]*/task/[0-9]*; do
        read -r s < "$t/stat" 2>/dev/null || continue
        rest=${s##*) }
        # shellcheck disable=SC2086
        set -- $rest
        case $1 in
            R|D)
                read -r comm < "$t/comm" 2>/dev/null
                read -r wchan < "$t/wchan" 2>/dev/null
                echo "T ${t#/proc/} $comm $1 ut=${12} st=${13} wchan=$wchan"
                while read -r line; do echo "   $line"; done < "$t/stack" 2>/dev/null
                ;;
        esac
    done
}

seen=0
n=0
while :; do
    n=$((n + 1))
    echo "=== sample $n up=$(uptime_now) rt=$(date +%s)"
    while read -r line; do
        case $line in
            intr*)
                # shellcheck disable=SC2086
                set -- $line
                echo "intr $2"
                ;;
            cpu*|ctxt*|procs_*) echo "$line" ;;
        esac
    done < /proc/stat
    read -r load < /proc/loadavg; echo "loadavg $load"
    read -r cs < /sys/devices/system/clocksource/clocksource0/current_clocksource; echo "clocksource $cs"
    while read -r line; do echo "I $line"; done < /proc/interrupts
    total=$(dmesg | wc -l)
    if [ "$total" -gt "$seen" ]; then
        dmesg | tail -n "$((total - seen))" | sed 's/^/K /'
        seen=$total
    fi
    if [ $((n % 6)) -eq 1 ] && [ "$mode" != light ]; then
        echo "B awk $(bench awk 'BEGIN{s=0;for(i=0;i<1000000;i++)s+=i;print s}')"
        echo "B dd $(bench dd if=/dev/zero of=/dev/null bs=1 count=100000)"
        # shellcheck disable=SC2016
        echo "B fork $(bench sh -c 'i=0; while [ $i -lt 20 ]; do /bin/true; i=$((i+1)); done')"
    fi
    if [ $((n % 6)) -eq 1 ]; then
        tasks
    fi
    sleep 5
done
