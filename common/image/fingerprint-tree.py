#!/usr/bin/env python3
"""Print reproducibility fingerprints of a directory tree, one line per group.

Usage: fingerprint-tree.py <root>

A group is each directory two levels below <root>/docker/overlay2 and
<root>/docker/image/overlay2/layerdb/sha256, and each other top-level entry. A
line shows the hash of the group's metadata (type, mode, owner, size, mtime,
rdev, link target, extended attributes) and the hash of its file contents.
Comparing the output of two builds names the layer and the kind of difference
when the data image is not reproducible.
"""
import hashlib
import os
import stat
import sys
from pathlib import Path


def group_of(root: Path, path: Path) -> str:
    parts = path.relative_to(root).parts
    if len(parts) >= 3 and parts[0] == "docker" and parts[1] == "overlay2" and parts[2] != "l":
        return "/".join(parts[:3])
    if len(parts) >= 6 and parts[:4] == ("docker", "image", "overlay2", "layerdb"):
        return "/".join(parts[:6])
    return "/".join(parts[:2]) if len(parts) > 1 else parts[0] if parts else "."


def main(root: Path) -> None:
    groups: dict[str, list] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(dirnames + filenames):
            path = Path(dirpath, name)
            info = path.lstat()
            xattrs = []
            try:
                for attr in sorted(os.listxattr(path, follow_symlinks=False)):
                    xattrs.append((attr, os.getxattr(path, attr, follow_symlinks=False)))
            except OSError:
                pass
            link = os.readlink(path) if stat.S_ISLNK(info.st_mode) else ""
            fields = {
                "type": stat.S_IFMT(info.st_mode), "mode": stat.S_IMODE(info.st_mode),
                "owner": (info.st_uid, info.st_gid),
                "size": info.st_size if not stat.S_ISDIR(info.st_mode) else 0,
                "mtime": info.st_mtime_ns, "rdev": info.st_rdev, "link": link, "xattrs": xattrs,
            }
            meta = repr((str(path.relative_to(root)), tuple(fields.values())))
            content = ""
            if stat.S_ISREG(info.st_mode):
                content = hashlib.sha256(path.read_bytes()).hexdigest()
            entry = groups.setdefault(group_of(root, path), [hashlib.sha256(), hashlib.sha256(), 0, {}, []])
            entry[0].update(meta.encode())
            entry[1].update(content.encode())
            entry[2] += 1
            # One hash per kind of metadata, so a difference names its kind.
            for key, value in fields.items():
                entry[3].setdefault(key, hashlib.sha256()).update(repr((str(path.relative_to(root)), value)).encode())
            entry[4].append((str(path.relative_to(root)), fields))
            parts = path.relative_to(root).parts
            if len(parts) >= 4 and parts[:2] == ("docker", "overlay2") and (len(parts) <= 5 or parts[3] != "diff"):
                print(f"path {'/'.join(parts)}")
    for name in sorted(groups):
        meta, content, count, kinds, listing = groups[name]
        parts = " ".join(f"{k}={h.hexdigest()[:8]}" for k, h in kinds.items())
        print(f"fingerprint {name} entries={count} meta={meta.hexdigest()[:16]} content={content.hexdigest()[:16]} {parts}")
        if count <= 12 and name.startswith("docker/overlay2/"):
            for rel, fields in listing:
                print(f"detail {rel} {fields}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
