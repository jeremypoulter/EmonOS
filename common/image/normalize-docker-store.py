#!/usr/bin/env python3
"""Make a freshly loaded Docker overlay2 data root reproducible and minimal.

Usage: normalize-docker-store.py <data-root> <source-date-epoch>

`docker load` into an empty data root leaves a valid image store, but two
loads of the same archive differ in the engine ID, in every layer's random
overlay2 directory name and short link name, in the `lastUpdated` stamps and
in daemon state (BoltDB files, networks, build cache). This script keeps only
the image and layer data, renames every layer directory after its layer chain
ID, derives the short link names from it, and fixes the timestamps, so the
same archive always gives the same bytes. Docker recreates everything it
removes on its next start.

Run it on the data root of a stopped dockerd that used the overlay2 graph
driver (the classic image store, not the containerd image store).
"""

import base64
import datetime
import hashlib
import os
import shutil
import sys
from pathlib import Path

# Everything below the data root except these is daemon state that dockerd
# recreates (and, for engine-id, regenerates on the device).
KEEP = {"image", "overlay2"}


def short_name(chain_id: str) -> str:
    """26 upper-case base32 characters, the shape Docker's own links have."""
    digest = hashlib.sha256(chain_id.encode()).digest()[:16]
    return base64.b32encode(digest).decode().rstrip("=")


def main(root: Path, epoch: int) -> None:
    for entry in list(root.iterdir()):
        if entry.name not in KEEP:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()

    layerdb = root / "image/overlay2/layerdb/sha256"
    overlay = root / "overlay2"
    if not layerdb.is_dir() or not overlay.is_dir():
        sys.exit(f"{root} is not an overlay2 data root with a classic image store")

    # Pass 1: read the old names. old cache ID -> (new cache ID, old and new link).
    cache_map: dict[str, str] = {}
    link_map: dict[str, str] = {}
    for layer in sorted(layerdb.iterdir()):
        old = (layer / "cache-id").read_text()
        new = layer.name  # the layer's chain ID, a 64-digit hex string
        cache_map[old] = new
        old_link = (overlay / old / "link").read_text()
        link_map[old_link] = short_name(new)
    if len(cache_map) != len(set(cache_map.values())):
        sys.exit("duplicate layer chain IDs")
    present = {p.name for p in overlay.iterdir()} - {"l"}
    if present != set(cache_map):
        sys.exit(f"overlay2 directories {sorted(present ^ set(cache_map))} do not match layerdb")

    # Pass 2: rewrite the link and lower files, then rename the directories.
    for old, new in cache_map.items():
        directory = overlay / old
        (directory / "link").write_text(link_map[(directory / "link").read_text()])
        lower = directory / "lower"
        if lower.exists():
            parts = [p.removeprefix("l/") for p in lower.read_text().split(":")]
            lower.write_text(":".join("l/" + link_map[p] for p in parts))
        (layerdb / new / "cache-id").write_text(new)
    for old, new in cache_map.items():
        os.rename(overlay / old, overlay / new)
    shutil.rmtree(overlay / "l")
    (overlay / "l").mkdir(mode=0o700)
    for new in cache_map.values():
        os.symlink(f"../{new}/diff", overlay / "l" / short_name(new))

    stamp = datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for last in (root / "image/overlay2/imagedb").rglob("lastUpdated"):
        last.write_text(stamp)

    # While the daemon extracts layers, overlayfs stamps bookkeeping xattrs
    # that hold random or filesystem-specific values: trusted.overlay.uuid on
    # each layer's diff directory and trusted.overlay.origin (a file handle on
    # the staging filesystem) on copied-up directories. Layers that are only
    # ever lower layers do not use them, so a rebuild would otherwise differ.
    # (opaque, redirect, whiteouts and impure are deterministic and are kept.)
    # An overlay mount also leaves scratch entries (#NNN, named after inode
    # numbers of the staging filesystem) in the work directory's own work/work.
    # They are recreated at the next mount and differ from build to build.
    for scratch in overlay.glob("*/work/work"):
        for leftover in list(scratch.iterdir()):
            if leftover.is_dir() and not leftover.is_symlink():
                shutil.rmtree(leftover)
            else:
                leftover.unlink()
    volatile = ("trusted.overlay.uuid", "trusted.overlay.origin")
    for directory in overlay.iterdir():
        diff = directory / "diff"
        if not diff.is_dir() or diff.is_symlink():
            continue
        for top, dirs, files in os.walk(diff):
            for name in [*dirs, *files, "."]:
                path = os.path.join(top, name)
                for attr in os.listxattr(path, follow_symlinks=False):
                    if attr in volatile:
                        os.removexattr(path, attr, follow_symlinks=False)

    # Docker's own metadata and directories get the epoch. The files inside the
    # layers (overlay2/<chain ID>/diff/...) keep the modification times their
    # layer archive gave them, as `docker load` would leave them; only a time
    # later than the epoch (extraction time, for directories the archive left
    # implicit) is clamped, so the result does not depend on when this ran.
    for path in [root, *root.rglob("*")]:
        parts = path.relative_to(root).parts
        in_payload = len(parts) > 2 and parts[0] == "overlay2" and parts[2] == "diff"
        mtime = min(path.lstat().st_mtime_ns, epoch * 10**9) if in_payload else epoch * 10**9
        os.utime(path, ns=(mtime, mtime), follow_symlinks=False)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), int(sys.argv[2]))
