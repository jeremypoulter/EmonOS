"""Repo wiring for the supervisor: how the shared EmonOS builds install it."""

import subprocess
from pathlib import Path

SUPERVISOR = Path(__file__).parents[1] / "common/supervisor"
ROOT = Path(__file__).parents[1]


def test_install_script_and_builds_wire_it(tmp_path):
    subprocess.run(["sh", str(SUPERVISOR / "install.sh"), str(tmp_path)], check=True)
    assert (tmp_path / "usr/lib/emonos/supervisor/emonos_supervisor/__main__.py").exists()
    assert (tmp_path / "usr/libexec/emonos-supervisor").stat().st_mode & 0o111
    assert (tmp_path / "etc/systemd/system/multi-user.target.wants/emonos-supervisor.service").is_symlink()
    assert "supervisor/install.sh" in (ROOT / "common/ota/prepare-target.sh").read_text()
    assert "python3" in (ROOT / "debian/mkosi.conf").read_text()
    assert "BR2_PACKAGE_PYTHON3" in (ROOT / "buildroot-external/Config.in").read_text()


def test_supervisor_package_is_self_contained():
    """The package must not reach into the rest of the repo, so it can be split out later."""
    for path in (SUPERVISOR / "emonos_supervisor").glob("*.py"):
        text = path.read_text()
        assert "common/" not in text and "buildroot" not in text.lower(), path.name
