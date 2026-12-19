"""Host-only checks of ci/update-ubuntu-builder.py."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "ci/update-ubuntu-builder.py"
spec = importlib.util.spec_from_file_location("update_ubuntu_builder", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64
TEXT = f"FROM ubuntu:24.04@{OLD}\nARG UBUNTU_SNAPSHOT=20261001T000000Z\n"


def test_new_digest_moves_digest_and_snapshot_together():
    out = module.rewrite(TEXT, NEW, "20261219T120000Z")
    assert out == f"FROM ubuntu:24.04@{NEW}\nARG UBUNTU_SNAPSHOT=20261219T120000Z\n"


def test_same_digest_changes_nothing():
    assert module.rewrite(TEXT, OLD, "20261219T120000Z") == TEXT


def test_snapshot_never_moves_backwards():
    out = module.rewrite(TEXT, NEW, "20260101T000000Z")
    assert "UBUNTU_SNAPSHOT=20261001T000000Z" in out and NEW in out


def test_snapshot_lags_now():
    now = datetime(2026, 12, 19, 13, 0, tzinfo=timezone.utc)
    assert module.snapshot_for(now) == "20261219T120000Z"


def test_dockerfile_pins_are_found():
    text = module.DOCKERFILE.read_text()
    assert module.FROM.search(text) and module.SNAPSHOT.search(text)
