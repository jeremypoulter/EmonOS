#!/usr/bin/env python3
"""Turn a Debian image's packages.txt (name=version per line) into a CycloneDX SBOM.

debian/mkosi.postinst.chroot records the installed packages because mkosi
deletes the dpkg database, so image scanners cannot read the image itself. This
builds the SBOM that `trivy sbom` scans instead.

    ci/packages-to-sbom.py PACKAGES_TXT OUTPUT_JSON [--arch arm64] [--release 13]
"""
import argparse
import json
import sys
import urllib.parse


# debian/build.sh appends these two from rpi-boot.lock (Raspberry Pi archive,
# not Debian), so they must not get pkg:deb/debian identities.
NOT_DEBIAN = {"linux-image", "raspi-firmware"}


def parse(lines):
    """Yield (name, version) for each `name=version` line, skipping blanks."""
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        name, sep, version = line.partition("=")
        if not sep or not name or not version:
            raise ValueError(f"line {number}: expected name=version, got {line!r}")
        yield name, version


def purl(name, version, arch, release):
    quote = lambda text: urllib.parse.quote(text, safe="")
    return f"pkg:deb/debian/{quote(name)}@{quote(version)}?arch={arch}&distro=debian-{release}"


def sbom(packages, arch, release):
    os_ref = "os-debian"
    components = [{
        "bom-ref": os_ref,
        "type": "operating-system",
        "name": "debian",
        "version": release,
    }]
    wanted = {(n, v) for n, v in packages if n not in NOT_DEBIAN}
    for name, version in sorted(wanted):
        ref = purl(name, version, arch, release)
        components.append({
            "bom-ref": ref,
            "type": "library",
            "name": name,
            "version": version,
            "purl": ref,
        })
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {"bom-ref": "emonos", "type": "application", "name": "emonos-debian"}},
        "components": components,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("packages")
    parser.add_argument("output")
    parser.add_argument("--arch", default="arm64")
    parser.add_argument("--release", default="13", help="Debian release number (trixie is 13)")
    args = parser.parse_args(argv)
    with open(args.packages, encoding="utf-8") as handle:
        try:
            packages = list(parse(handle))
        except ValueError as error:
            sys.exit(f"{args.packages}: {error}")
    if not packages:
        sys.exit(f"{args.packages}: no packages listed")
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(sbom(packages, args.arch, args.release), handle, indent=2)
        handle.write("\n")
    print(f"{len(packages)} packages -> {args.output}")


if __name__ == "__main__":
    main()
