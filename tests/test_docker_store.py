"""Host-only checks for the unpacked Docker image store (#97)."""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
IMAGE_DIR = ROOT / "common/image"


def engine_lock() -> dict[str, str]:
    return dict(line.split("=", 1) for line in (IMAGE_DIR / "docker-engine.lock").read_text().splitlines()
                if line and not line.startswith("#"))


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "debian.Dockerfile"])
def test_builder_images_carry_the_pinned_engine(dockerfile):
    """The version and hashes in each builder image equal docker-engine.lock."""
    lock = engine_lock()
    text = (ROOT / "ci/builder" / dockerfile).read_text()
    assert f"ARG DOCKER_ENGINE_VERSION={lock['version']}\n" in text
    assert f"ARG DOCKER_ENGINE_SHA256_X86_64={lock['sha256.x86_64']}\n" in text
    assert f"ARG DOCKER_ENGINE_SHA256_AARCH64={lock['sha256.aarch64']}\n" in text
    assert "sha256sum -c" in text


def test_daemon_json_does_not_pin_the_image_store():
    """Docker picks the store from the data root: a populated overlay2/ (factory image) keeps overlay2,
    an empty one (a device updated from an older image) keeps the containerd store. Pinning overlay2
    would hide an updated device's images and, through the overlay2/ directory the new slot creates,
    the rollback slot's too."""
    for board in ("pc/x86-64-vm", "raspberrypi/rpi4"):
        config = json.loads((ROOT / f"buildroot-external/board/{board}/rootfs-overlay/etc/docker/daemon.json").read_text())
        assert "storage-driver" not in config
        assert "features" not in config


def test_both_builds_pass_the_shipped_docker_version():
    assert "TARGET_DOCKER_VERSION" in (ROOT / "common/app/preload-images.sh").read_text()
    assert "TARGET_DOCKER_VERSION" in (ROOT / "debian/build.sh").read_text()


def make_store(root: Path, cache_ids: dict[str, str], opaque_order=False) -> None:
    """A tiny overlay2 data root: chain ID -> random cache ID, two layers, one image."""
    layerdb = root / "image/overlay2/layerdb/sha256"
    (root / "image/overlay2/imagedb/metadata/sha256/aa").mkdir(parents=True)
    (root / "image/overlay2/imagedb/metadata/sha256/aa/lastUpdated").write_text("2026-01-01T00:00:00Z")
    (root / "overlay2/l").mkdir(parents=True)
    shorts = {}
    for index, (chain, cache) in enumerate(cache_ids.items()):
        (layerdb / chain).mkdir(parents=True)
        (layerdb / chain / "cache-id").write_text(cache)
        (root / "overlay2" / cache / "diff").mkdir(parents=True)
        (root / "overlay2" / cache / "diff/file").write_text(chain)
        short = f"{cache[:26].upper()}"
        shorts[cache] = short
        (root / "overlay2" / cache / "link").write_text(short)
        os.symlink(f"../{cache}/diff", root / "overlay2/l" / short)
        if index:
            lower = ":".join(f"l/{shorts[c]}" for c in list(cache_ids.values())[:index][::-1])
            (root / "overlay2" / cache / "lower").write_text(lower)
    for junk in ("engine-id", "buildkit/cache.db", "network/files/local-kv.db", "containerd/daemon/x"):
        (root / junk).parent.mkdir(parents=True, exist_ok=True)
        (root / junk).write_text(str(os.getpid()))


def tree(root: Path) -> dict[str, object]:
    out = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            out[rel] = ("link", os.readlink(path), path.lstat().st_mtime)
        elif path.is_file():
            out[rel] = ("file", path.read_bytes(), path.stat().st_mtime)
        else:
            out[rel] = ("dir", path.stat().st_mtime)
    return out


def test_normalised_store_does_not_depend_on_random_names(tmp_path):
    chains = ["1" * 64, "2" * 64]
    first, second = tmp_path / "first", tmp_path / "second"
    make_store(first, dict(zip(chains, ["a" * 64, "b" * 64])))
    make_store(second, dict(zip(chains, ["c" * 64, "d" * 64])))
    for root in (first, second):
        subprocess.run([sys.executable, "-I", str(IMAGE_DIR / "normalize-docker-store.py"),
                        str(root), "1764000000"], check=True)
    assert tree(first) == tree(second)
    assert {p.name for p in first.iterdir()} == {"image", "overlay2"}
    # Layers are named after their chain IDs and the links and lower files follow.
    top = first / "overlay2" / chains[1]
    link0 = (first / "overlay2" / chains[0] / "link").read_text()
    assert (top / "lower").read_text() == f"l/{link0}"
    assert os.readlink(first / "overlay2/l" / link0) == f"../{chains[0]}/diff"
    assert (first / "image/overlay2/layerdb/sha256" / chains[1] / "cache-id").read_text() == chains[1]
    assert int((top / "diff/file").stat().st_mtime) == 1764000000  # extraction time is clamped


def test_normaliser_keeps_older_layer_file_times(tmp_path):
    """Files inside layers keep the times their archive gave them, as docker load leaves them."""
    chain = "1" * 64
    make_store(tmp_path, {chain: "a" * 64})
    payload = tmp_path / "overlay2" / ("a" * 64) / "diff/file"
    os.utime(payload, (946684800, 946684800))
    subprocess.run([sys.executable, "-I", str(IMAGE_DIR / "normalize-docker-store.py"),
                    str(tmp_path), "1764000000"], check=True)
    assert int((tmp_path / "overlay2" / chain / "diff/file").stat().st_mtime) == 946684800
    assert int((tmp_path / "overlay2" / chain / "link").stat().st_mtime) == 1764000000


def test_normaliser_refuses_a_store_that_is_not_overlay2(tmp_path):
    (tmp_path / "image").mkdir()
    result = subprocess.run([sys.executable, "-I", str(IMAGE_DIR / "normalize-docker-store.py"),
                             str(tmp_path), "1"], capture_output=True, text=True)
    assert result.returncode != 0
    assert "overlay2" in result.stderr


def test_store_builder_needs_root_and_the_matching_engine(tmp_path):
    env = {**os.environ, "SOURCE_DATE_EPOCH": "1", "TARGET_DOCKER_VERSION": "5:29.10.2-1~debian"}
    script = str(IMAGE_DIR / "build-docker-store.sh")
    result = subprocess.run(["sh", script, "a", str(tmp_path / "r"), str(tmp_path / "m")],
                            capture_output=True, text=True, env={**env, "EMONOS_DOCKER_ENGINE_DIR": str(tmp_path)})
    assert result.returncode != 0
    assert "root" in result.stderr or "no dockerd" in result.stderr
    if os.geteuid() == 0:
        fake = tmp_path / "dockerd"
        fake.write_text("#!/bin/sh\necho 'Docker version 28.3.3, build x'\n")
        fake.chmod(0o755)
        result = subprocess.run(["sh", script, "a", str(tmp_path / "r"), str(tmp_path / "m")],
                                capture_output=True, text=True, env={**env, "EMONOS_DOCKER_ENGINE_DIR": str(tmp_path)})
        assert result.returncode != 0
        assert "28.3.3" in result.stderr and "29.10.2" in result.stderr


def test_data_image_keeps_the_owners_of_the_layer_files():
    """Chowning the staged tree to root must skip the Docker store (www-data, redis, ... own layer files)."""
    script = (IMAGE_DIR / "make-data-image.sh").read_text()
    assert 'chown -R 0:0 "$1"' not in script
    assert '-path ./docker -prune' in script


def test_chown_skips_the_store_even_for_odd_staging_paths(tmp_path):
    """The traversal used by make-data-image.sh, with a stub chown, in a path with a bracket and a trailing slash."""
    script = (IMAGE_DIR / "make-data-image.sh").read_text()
    line = next(l.strip() for l in script.splitlines() if "-path ./docker -prune" in l)
    stage = tmp_path / "[build]" / "stage"
    (stage / "docker/overlay2/x/diff").mkdir(parents=True)
    (stage / "docker/overlay2/x/diff/f").write_text("x")
    (stage / "other").write_text("y")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "chown.log"
    (bindir / "chown").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {shlex.quote(str(log))}\n')
    (bindir / "chown").chmod(0o755)
    subprocess.run(["sh", "-c", line, "sh", f"{stage}/"], check=True,
                   env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"})
    logged = log.read_text()
    assert "./other" in logged
    assert "docker/" not in logged.replace("./docker\n", "")
