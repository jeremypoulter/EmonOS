"""Host-only checks of ci/packages-to-sbom.py, which feeds the scheduled CVE scan."""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "ci/packages-to-sbom.py"


def run(tmp_path, text, *extra):
    source = tmp_path / "packages.txt"
    source.write_text(text)
    out = tmp_path / "sbom.json"
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(source), str(out), *extra],
        capture_output=True, text=True,
    )
    return result, out


def test_builds_cyclonedx_with_os_and_purls(tmp_path):
    result, out = run(tmp_path, "systemd=257.9-1~deb13u1\nbash=5.2.37-2+b5\n\n", "--arch", "amd64")
    assert result.returncode == 0, result.stderr
    bom = json.loads(out.read_text())
    assert bom["bomFormat"] == "CycloneDX"
    kinds = {c["name"]: c["type"] for c in bom["components"]}
    assert kinds["debian"] == "operating-system"
    purls = {c["purl"] for c in bom["components"] if "purl" in c}
    assert "pkg:deb/debian/bash@5.2.37-2%2Bb5?arch=amd64&distro=debian-13" in purls
    assert "pkg:deb/debian/systemd@257.9-1~deb13u1?arch=amd64&distro=debian-13" in purls


def test_rejects_malformed_line(tmp_path):
    result, _ = run(tmp_path, "bash 5.2\n")
    assert result.returncode != 0
    assert "expected name=version" in result.stderr


def test_rejects_empty_list(tmp_path):
    result, _ = run(tmp_path, "\n")
    assert result.returncode != 0


def test_skips_pi_records_and_deduplicates(tmp_path):
    text = "bash=5.2\nbash=5.2\nlinux-image=1:6.18.65-1+rpt1\nraspi-firmware=1:1.2-1\n"
    result, out = run(tmp_path, text)
    assert result.returncode == 0, result.stderr
    bom = json.loads(out.read_text())
    refs = [c["bom-ref"] for c in bom["components"]]
    assert len(refs) == len(set(refs))
    names = {c["name"] for c in bom["components"]}
    assert names == {"debian", "bash"}
    assert bom["metadata"]["component"]["type"] == "application"
