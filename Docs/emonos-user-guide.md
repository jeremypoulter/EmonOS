# EmonOS PoC user guide

This guide covers building, flashing, booting, updating and testing the current
EmonOS proof of concept. The tested targets are x86-64 QEMU and a Raspberry Pi
4. The images are immutable A/B systems with one persistent data partition.

> **PoC, not a production appliance.** The development signing key, test
> application credentials, clock policy and local test network are not
> production security mechanisms. Do not expose the test stack to an untrusted
> network or reuse the development private key for release images.

## 1. Host setup and signing key

Use a Linux build host with Git/submodules, Buildroot's normal compiler and
build prerequisites, Docker, Python 3, QEMU/KVM, and enough space for the
Buildroot output. The top-level `Makefile` pins UTC and the Buildroot source
epoch. See [README.md](../README.md) and `.github/workflows/ci.yml` for the
CI-validated host package list.

Create the local PoC signing credentials once:

```sh
make rauc_dev_keys
```

The private key is `output/signing/dev-key.pem`; it is ignored by Git and must
stay private. Back it up securely if you need to build updates trusted by an
already-flashed device. The public certificate is baked into each image. CI
uses an ephemeral key which local devices do not trust.

## 2. Build images

```sh
make emonos_x86_64_vm
make emonos_rpi4
```

Each command produces a seven-partition disk image and a signed `.raucb`
bundle. The Pi build is a real aarch64 cross-build, not a QEMU-user build.
The bundle contains only the padded kernel and system-slot images; it does
not change the shared boot files, U-Boot/GRUB firmware, bootstate or data.

The Pi factory image now initializes two redundant U-Boot environment copies.
Its RAUC compatibility ID is `emonos-rpi4-bootstate-v2`; older single-copy Pi
images intentionally reject bundles built for this format. Back up the card
and factory-reflash an older Pi image before using these bundles. The reflash
erases its data partition; RAUC updates continue to preserve both shared boot
files and bootstate.

Default artifacts:

| Target | Disk image | Signed bundle |
|---|---|---|
| x86-64 VM | `output/x86-64-vm/images/emonos-x86-64-vm.img` | `output/x86-64-vm/images/emonos-x86-64-vm.raucb` |
| Raspberry Pi 4 | `output/rpi4/images/emonos-rpi4.img` | `output/rpi4/images/emonos-rpi4.raucb` |

`EMONOS_VERSION` defaults to `0.1.0`. To build an update, retain the v1 disk
and bundles **before** changing that version: the next `make` replaces the
default output images. Use the same `output/signing/` key for every bundle
that must be trusted by the device. Bundle hashes can differ between builds
because RAUC's verity salt/signing metadata is generated; disk image
repeatability is checked at a fixed output path.

## 3. Flash and first boot (Pi)

> **Full-card flash warning:** writing `emonos-rpi4.img` erases the selected
> card, including feeds, database, machine ID, SSH keys and prior update
> state. Back up anything needed first. Never guess the output device.

Identify the card by model and size, unmount its partitions, then write the
whole image to the **disk device**, not a partition. On the current bench,
use the included [`flash.sh`](../flash.sh), which checks Tasmota status and
queries `usbsdmux ... get` before acting. If the mux is already in host mode,
it does not toggle it again; if it is in DUT mode, it switches to host mode.
Some readers appear as a 0-byte disk even with no card inserted, so the script
waits for the selected whole-disk device to reach the image's capacity, then
verifies udev model `sdFST_HS-SD_MMC` and serial `00048.01903`. It flashes,
returns the mux to DUT mode and powers the Pi on. Its default target is the stable
`/dev/disk/by-id/usb-LinuxAut_sdFST_HS-SD_MMC_00048.01903-0:0`; inspect `lsblk`
first and override `EMONOS_FLASH_DEVICE`, `EMONOS_FLASH_MODEL` and
`EMONOS_FLASH_SERIAL` if your SD-mux reader has a different identity:

```sh
./flash.sh status
lsblk -p -o NAME,SIZE,MODEL,TRAN,FSTYPE,MOUNTPOINTS
EMONOS_FLASH_DEVICE=/dev/sdX ./flash.sh flash
```

`flash.sh` uses the Tasmota UI status/toggle endpoint because `/cm` returns
an empty response from the current switch firmware. Its power setter checks
state first, so `./flash.sh on` and `./flash.sh off` are safe to repeat. Before
writing, the flash path rechecks mux mode, reader identity and capacity while
keeping the stable by-id path. Raspberry Pi Imager receives the path's
canonical `/dev/sdX` node because it rejects the by-id alias for this fixed
USB reader; the identity and capacity are rechecked immediately before that
node is passed to Imager. On failure it attempts to return the mux to
DUT; it powers the Pi on only after confirming DUT mode. If mux recovery fails,
the Pi is left off for manual recovery. The script waits up to 60 seconds for
SD media; override the wait with `EMONOS_SD_WAIT_SECONDS`. You can also use
Raspberry Pi Imager or `dd` manually, but then you must perform the SD-mux
and power sequence yourself. `usbsdmux` and `imager` are discovered on
`PATH` first; set `EMONOS_SDMUX` or `EMONOS_IMAGER` if installed elsewhere.
Use `./flash.sh mux-status` to read the mux mode; the script resolves its
`/dev/sg*` control node by reader model because SCSI-generic numbering changes
between connections. Override with `EMONOS_SDMUX_DEVICE` if more than one
reader with the same model is attached; `EMONOS_SDMUX_SCSI_MODEL` changes the
model match.
Re-run `lsblk` after writing and confirm the intended card layout.

The image initializes both A/B payloads, with A bootable and B initially
ineligible. The data partition grows to the installed card capacity on first
boot. Allow several minutes for Docker and the application stack. Health
checks and successful slot commits are recorded under `/mnt/data/health/`.
Although the compact factory image is about 3.4 GiB, the runtime still needs
at least a 6 GiB data filesystem; use an SD card of 8 GB or larger. `flash.sh`
enforces the original full-layout-equivalent minimum media size as well as
checking that the compact image fits. Override only if the system's minimum
runtime partition layout has deliberately changed, with
`EMONOS_MIN_CARD_BYTES`.

### First-boot time and card speed

The factory image carries its application container images already unpacked
into Docker's data directory (`/var/lib/docker`, kept on the data partition).
First boot therefore only grows the data partition, trims its free space and
starts the stack: no image is loaded. Before this change a first boot wrote
1.2 GB of small files through `docker load`, which took 5 to 12 minutes on the
bench Pi 4 and was bound by the card's write speed, not by the Pi (issue #97).
The target is a healthy application in under two minutes with no reboot.

What a first boot still does depends on the card only for a few hundred MB of
writes (the database's first initialisation). A worn or slow card makes that
slower, not minutes slower.

**Card recommendation.** Use a new card, or one that has been erased, from a
known brand: 16 GB or larger, UHS-I, application performance class **A1 or
better** (at least 1500 random read and 500 random write IOPS). Avoid
unbranded cards and old cards that have been written full many times (a reused
emonSD card): on the bench card, the same 512 MB write took 58 s when worn
(8.8 MB/s), 19 s once trimmed (27 MB/s). Ongoing database and feed writes
benefit from the same card quality, so the guidance is not only about first
boot. A USB SSD is faster still but needs bootloader support that the factory
image does not set up.

The first boot trims the data partition's free space once (`.trimmed` marker
on the data partition). Raspberry Pi Imager and `dd` never discard, so without
a trim the card has to erase blocks while it writes. The trim took 2.6 s on the
bench card. A card or USB adapter that does not support discard is skipped.

An image built in archive mode (`EMONOS_PRELOAD=archive`, for hosts that cannot
build the store) still loads `images.tar` on the first boot. That path first
waits up to 60 s for the clock to be set from the network (a Pi has no clock
of its own), because a clock step in the middle of a load makes it fail and
retry. Factory images do not take that path: they carry the completion marker,
so an archive placed on the data partition later is discarded, not loaded.

Measured on a Pi 4 with a SanDisk 16 GB card (8.8 MB/s sequential write when
worn, 27 MB/s freshly trimmed), wired Ethernet, from power-on to a committed
health check, on a fresh flash:

| Build | Time to healthy app |
| --- | --- |
| Buildroot, images loaded at first boot (before #97) | 5.5 to 7 min |
| Debian, images loaded at first boot (before #97) | 5.3 to 5.4 min |
| Buildroot, prebuilt store, zero-filled card | about 70 to 80 s, one boot |

The prebuilt-store figure is a single run on an erased card; a worn card was
not measured. A card that has been written full many times (a reused emonSD
card) took 701 s for the old load alone.

## 4. Console, status and SSH

The Pi serial console is 115200 8N1. Prefer the stable USB-port path, not a
numbered `/dev/ttyUSB*` device:

```sh
ls -l /dev/serial/by-path/
EMONOS_PI_SERIAL=/dev/serial/by-path/<usb-port-path> tests/run.sh rpi4 -q
```

Do not open the same serial port in PlatformIO/minicom while labgrid is using
it. Root SSH is key-only. Add a public key through the serial console:

```sh
umask 077
mkdir -p /mnt/data/ssh/authorized_keys
cat >> /mnt/data/ssh/authorized_keys/root
# paste one public key, press Enter, then Ctrl-D
systemctl restart sshd
```

Useful read-only status commands:

```sh
rauc status --detailed
rauc info /mnt/data/<bundle>.raucb
cat /usr/lib/emonos/version
grep -o 'rauc.slot=[AB]' /proc/cmdline
fw_printenv BOOT_ORDER BOOT_A_LEFT BOOT_B_LEFT   # Pi only
systemctl --failed --no-pager
```

The expected development account is `emonospoc` with PoC password
`poc-password-123` if factory provisioning is needed. This is public test
credential material: do not use it as a real user password.

## 5. Shared test suite and reports

Install test dependencies once:

```sh
python3 -m venv .venv
.venv/bin/pip install -r tests/requirements.txt
```

Run the shared suite on x86:

```sh
tests/run.sh x86-64-vm -q
```

Run it on the Pi using the serial path above. Reports are written to:

```text
output/test-results/<target>/junit.xml
output/test-results/<target>/labgrid/
```

Set `EMONOS_TEST_REPORT_DIR` to choose a different report directory. Labgrid
logs include test commands and console traffic; treat them as sensitive when
using a test API key. The generated acceptance map is
[`emonos-test-coverage.md`](emonos-test-coverage.md); regenerate/check it with
`python3 tests/requirement_coverage.py` and
`python3 tests/requirement_coverage.py --check`.

Optional normal-suite checks:

```sh
# Larger disposable VM disk: verify data-partition growth.
EMONOS_QEMU_DISK_SIZE=10G tests/run.sh x86-64-vm -q \
  -k 'data_partition_growth or persistent_identity_and_ssh'

# Guest software reboot: verify feed, machine ID, SSH key and units.
EMONOS_RUN_REBOOT_TEST=1 tests/run.sh x86-64-vm -q -k feed_survives_reboot
EMONOS_PI_SERIAL=/dev/serial/by-path/<usb-port-path> \
  EMONOS_RUN_REBOOT_TEST=1 tests/run.sh rpi4 -q -k feed_survives_reboot
```

On a host whose QEMU cannot use io_uring, add
`EMONOS_QEMU_DISABLE_IO_URING=1`. The launcher retries only that specific QEMU
startup failure; it does not retry guest-test failures.

### Existing test-account API key (optional)

Repeated app checks can trigger emoncms' login throttle. Do not repeatedly try
passwords or reset the persistent DB. If you already have the test user's
32-character write API key, place it in a protected host file named
`write-key` alongside `tests/app-check-with-key.sh` in a temporary directory:

```sh
mkdir -m 700 -p output/test-state/pi-test-api
install -m 755 tests/app-check-with-key.sh output/test-state/pi-test-api/
install -m 600 /secure/location/write-key output/test-state/pi-test-api/write-key
```

Find the wired host address with `ip -4 -brief address`, then in a separate
terminal serve **only this temporary directory** on the isolated bench LAN:

```sh
python3 -m http.server 8767 --bind <wired-host-ip> \
  --directory output/test-state/pi-test-api
```

Run the Pi suite with:

```sh
EMONOS_PI_SERIAL=/dev/serial/by-path/<usb-port-path> \
EMONOS_APP_TEST_API_URL=http://<wired-host-ip>:8767 \
tests/run.sh rpi4 -q
```

The guest fetches the script and key over this temporary local HTTP server;
the key is expanded inside the guest and is not placed in pytest command-line
arguments or labgrid logs. Stop the server and remove the temporary key file
when finished. This is a bench-only workaround, not production secret
delivery.

## 6. Signed update tests (opt-in and slot-writing)

The following tests write an inactive OS slot and reboot. Preserve the healthy
v1 image and both v2 bundles before rebuilding. The Pi is tested in place
without a full-card flash; stage bundles under `/mnt/data`.

The healthy update test installs v2 into B, waits for health-based `mark-good`,
reboots B again, and preserves the feed. On Pi, set
`EMONOS_WP7_RESTORE_A=1` if the next test should return to A explicitly.
`EMONOS_WP7_RESTORE_A` is useful when running the healthy and broken update
tests sequentially on one card.

The broken update must still boot B; only the app unit is faulted. Build it
with `EMONOS_VERSION=0.2.0-broken EMONOS_APP_FAULT=fail-start`, then run
`EMONOS_RUN_ROLLBACK_TEST=1`. The guest's own five-minute monitor must record
the failure and reboot to A; the test does not request that reboot.

For the exact x86 v1/v2 bundle preparation and opt-in commands, see the
[WP6 section in README.md](../README.md#wp6-update-round-trip-opt-in) and
[`test_rollback.py`](../tests/test_rollback.py). For the Pi, use
`test_stage_pi_health_bundle` with `EMONOS_WP7_BUNDLE_URL`, then set
`EMONOS_WP7_BUNDLE_PATH` and `EMONOS_WP7_BUNDLE_HOST` for the gated install.

Example x86 invocations, after preserving a v1 disk and building each bundle:

```sh
EMONOS_RUN_COMMIT_TEST=1 EMONOS_QEMU_BASE_DISK="$PWD/output/wp7/x86-v1-health.img" \
EMONOS_QEMU_RAUC_BUNDLE="$PWD/output/wp7/x86-v2-healthy.raucb" \
EMONOS_WP7_BUNDLE_HOST="$PWD/output/wp7/x86-v2-healthy.raucb" \
tests/run.sh x86-64-vm -q -k healthy_update_commits_and_reboots

EMONOS_RUN_ROLLBACK_TEST=1 EMONOS_QEMU_BASE_DISK="$PWD/output/wp7/x86-v1-health.img" \
EMONOS_QEMU_RAUC_BUNDLE="$PWD/output/wp7/x86-v2-broken.raucb" \
EMONOS_WP7_BUNDLE_HOST="$PWD/output/wp7/x86-v2-broken.raucb" \
tests/run.sh x86-64-vm -q -k broken_update_rolls_back_autonomously
```

For Pi, first stage the selected public bundle from the temporary local server,
then run the corresponding gated test over the serial console:

```sh
EMONOS_PI_SERIAL=/dev/serial/by-path/<usb-port-path> \
EMONOS_WP7_BUNDLE_URL=http://<wired-host-ip>:8767/rpi4-v2-healthy.raucb \
EMONOS_WP7_BUNDLE_HOST="$PWD/output/wp7/rpi4-v2-healthy.raucb" \
tests/run.sh rpi4 -q -k stage_pi_health_bundle

EMONOS_PI_SERIAL=/dev/serial/by-path/<usb-port-path> EMONOS_RUN_COMMIT_TEST=1 \
EMONOS_WP7_BUNDLE_HOST="$PWD/output/wp7/rpi4-v2-healthy.raucb" \
EMONOS_WP7_BUNDLE_PATH=/mnt/data/wp7-staged.raucb EMONOS_WP7_RESTORE_A=1 \
tests/run.sh rpi4 -q -k healthy_update_commits_and_reboots
```

Stage the broken Pi bundle to the same data path and run
`EMONOS_RUN_ROLLBACK_TEST=1 ... -k broken_update_rolls_back_autonomously`.
Each gated update overwrites only the inactive OS pair; it does not replace
the data partition.

## 7. Interrupted-install / power-cut test (T7)

The x86 test kills its own QEMU during observed inactive-rootfs writes and
restarts the same raw test disk and firmware state. It writes a fresh sparse
raw test copy under `output/test-state/`; the factory image is not modified.
See [the T7 instructions](../README.md#interrupted-install-vm-test-t7).

The Pi test deliberately cuts **Power1** for five seconds after the guest
watcher observes 75–85% global RAUC progress while copying `rootfs.1`. Before
running it, verify that the single-channel relay powers **only this Pi** and is
ON. The test uses `flash.sh off/on`, which reads the relay state before each
toggle and verifies the restored state. Set `EMONOS_TASMOTA_URL` if the relay's
web UI is not at the default `http://172.16.0.137`. The test cuts/restores Pi
power, then
expects the previous active A slot to boot with persistent data intact. It
does not reflash or reset bootstate. The tested bench Tasmota endpoint is
`http://172.16.0.137`. Do not run the test if the outlet mapping differs or
another device shares the relay.

Both T7 tests are gated by `EMONOS_RUN_POWER_CUT_TEST=1`. Keep the resulting
`cut-evidence.json`; it records the cut phase, changed inactive-slot hash,
relay/QEMU action and recovery assertions. Do not use graceful shutdown or
snapshot restoration for T7.
