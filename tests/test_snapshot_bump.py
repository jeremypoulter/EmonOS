"""Host-only checks of ci/update-snapshot.py."""

import importlib.util
import re
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "ci/update-snapshot.py"
spec = importlib.util.spec_from_file_location("update_snapshot", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

DEBIAN = module.DISTROS["debian"]
UBUNTU = module.DISTROS["ubuntu"]
INDEX = "".join(
    f'<a href="{stamp}/">x</a>\n'
    for stamp in ("20261201T000000Z", "20261209T120000Z", "20261211T120000Z", "20261213T080000Z")
)
OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64


def test_debian_picks_newest_capture_at_least_two_days_old():
    now = module.parse_stamp("20261213T090000Z")
    # 20261211T120000Z is 45 h old (too fresh); 20261209T120000Z is the newest settled one.
    assert module.pick(INDEX, now, DEBIAN) == "20261209T120000Z"


def test_ubuntu_stamp_lags_now_by_an_hour():
    now = module.parse_stamp("20261219T130000Z")
    assert module.cutoff(now, UBUNTU).strftime(module.FORMAT) == "20261219T120000Z"


def test_every_pin_is_found_and_debian_pins_agree():
    for config in module.DISTROS.values():
        values = set()
        for path, pattern in config["targets"]:
            match = pattern.search(path.read_text())
            assert match, path
            values.add(match.group(2))
        assert len(values) == 1
    assert UBUNTU["from"].search(UBUNTU["dockerfile"].read_text())


def ubuntu_config(tmp_path, digest=OLD, stamp="20261001T000000Z"):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(f"FROM ubuntu:24.04@{digest}\nARG UBUNTU_SNAPSHOT={stamp}\n")
    return {**UBUNTU, "dockerfile": dockerfile,
            "targets": [(dockerfile, re.compile(r"(ARG UBUNTU_SNAPSHOT=)(\d{8}T\d{6}Z)"))]}


def test_ubuntu_new_digest_moves_digest_and_snapshot_together(tmp_path):
    config = ubuntu_config(tmp_path)
    assert module.move_pins(config, "20261219T120000Z", NEW)
    assert config["dockerfile"].read_text() == f"FROM ubuntu:24.04@{NEW}\nARG UBUNTU_SNAPSHOT=20261219T120000Z\n"


def test_ubuntu_same_digest_changes_nothing(tmp_path):
    config = ubuntu_config(tmp_path)
    before = config["dockerfile"].read_text()
    assert not module.move_pins(config, "20261219T120000Z", OLD)
    assert config["dockerfile"].read_text() == before


def test_snapshot_never_moves_backwards_without_a_digest(tmp_path):
    config = ubuntu_config(tmp_path)
    assert not module.move_pins(config, "20260101T000000Z")
    assert "UBUNTU_SNAPSHOT=20261001T000000Z" in config["dockerfile"].read_text()


def test_new_digest_always_moves_the_snapshot_with_it(tmp_path):
    config = ubuntu_config(tmp_path)
    module.move_pins(config, "20260101T000000Z", NEW)
    assert config["dockerfile"].read_text() == f"FROM ubuntu:24.04@{NEW}\nARG UBUNTU_SNAPSHOT=20260101T000000Z\n"


def test_ubuntu_branch_is_keyed_on_the_digest(tmp_path):
    config = ubuntu_config(tmp_path, digest=NEW)
    assert module.describe(config)["branch"] == "deps/ubuntu-builder-" + "b" * 12
