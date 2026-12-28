# Buildroot against Debian measurement scripts (#63)

These produce the numbers in `Docs/os-comparison.md` for the four images
`pi4-buildroot`, `pi4-debian`, `x86-buildroot` and `x86-debian`. They are
bench scripts: the Pi runs need the bench described in `README.md` (serial
console, Tasmota power, SD mux through `flash.sh`); the x86 runs need QEMU/KVM.

```sh
export EMONOS_COMPARE_DIR=~/emonos-compare-<sha>   # work directory
export EMONOS_PI_SERIAL=/dev/serial/by-path/...    # Pi console, Pi targets only
# optional: EMONOS_FLASH (default ./flash.sh), EMONOS_TASMOTA_URL
mkdir -p "$EMONOS_COMPARE_DIR/art"                 # CI artifacts, one directory per target
```

Put each CI artifact (`emonos-<variant>-<target>`) unzipped in
`$EMONOS_COMPARE_DIR/art/<target>/`, then:

| Script | Measures |
| --- | --- |
| `facts.sh <target>` | image, squashfs, bundle and artifact sizes, partition layout |
| `versions.py` | package and library versions per image, and the differences |
| `measure.py <target> first normal idle off` | first boot, three normal boots, idle CPU/memory, clean power off |
| `firstboot-probe.py <target>` | sampled state during a first boot (preload progress) |
| `update.py <target>` | install of the image's own bundle, then a broken bundle and the rollback |
| `collect.sh` | runs on the target: Python footprint, services, modules |
| `summarize.py`, `tables.py [previous-dir]` | CSV summary and the Markdown tables, with deltas against an earlier run |
| `flash-off.sh` | flash a Pi image through the SD mux and leave the Pi off |

Static criteria (sizes, versions, package list) need no hardware. The weekly
`os-scan` workflow covers the SBOM and CVE report; the build evidence record
(`ci/record-build-evidence.sh`) is produced by every build. One run per cell
is noise-prone: repeat before reading a difference of a few seconds or MiB.
