# Host build environment for the EmonOS Debian variant (VARIANT=debian).
#
# Adapted from ramcq's mkosi proof of concept. The Ubuntu builder next to this
# file is for Buildroot; mkosi needs the newer Debian trixie packages.
#
# Every tool here is a Debian package. Nothing is compiled except (on the
# Pi) U-Boot, because EmonOS's boot-state layout needs a custom config.
# Pin the base digest and DEBIAN_SNAPSHOT together for reproducible builds.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 TZ=UTC

# The base image has no CA bundle and the snapshot service is HTTPS-only, so
# bootstrap ca-certificates from the base image's archive first.
RUN apt-get update \
 && apt-get install --yes --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/*

ARG DEBIAN_SNAPSHOT=20261226T023110Z
RUN if [ -n "$DEBIAN_SNAPSHOT" ]; then \
      printf '%s\n' \
        'Types: deb' \
        "URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" \
        'Suites: trixie trixie-updates' 'Components: main' \
        'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' '' \
        'Types: deb' \
        "URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}" \
        'Suites: trixie-security' 'Components: main' \
        'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
        > /etc/apt/sources.list.d/debian.sources; \
      echo 'Acquire::Check-Valid-Until "false";' > /etc/apt/apt.conf.d/99snapshot; \
    fi

# mkosi turns .debs into a root tree; the rest is EmonOS's existing
# image assembly (genimage, RAUC bundles, GRUB/U-Boot environments).
RUN apt-get update && apt-get install -y --no-install-recommends \
      mkosi apt dpkg debian-archive-keyring ca-certificates curl gpg git openssl \
      squashfs-tools genimage rauc dosfstools mtools e2fsprogs \
      grub-common u-boot-tools ovmf python3 docker-cli \
 && if [ "$(dpkg --print-architecture)" = amd64 ]; then \
      apt-get install -y --no-install-recommends grub-efi-amd64-bin; \
    fi \
 && rm -rf /var/lib/apt/lists/*

# The pinned Docker engine that builds the unpacked application image store
# (common/image/build-docker-store.sh). Keep the version and hashes equal to
# common/image/docker-engine.lock (tests/test_docker_store.py checks this).
ARG DOCKER_ENGINE_VERSION=29.10.2
ARG DOCKER_ENGINE_SHA256_X86_64=6813af07af22b513006ef8c5a06ce9de8e19342274fdd300999ebd11ef5501d9
ARG DOCKER_ENGINE_SHA256_AARCH64=99b00c61e432feedd1c723fb95c9d8b639e7d46948d527346764f467611d205f
RUN arch=$(uname -m) \
 && case "$arch" in \
      x86_64) sha=$DOCKER_ENGINE_SHA256_X86_64 ;; \
      aarch64) sha=$DOCKER_ENGINE_SHA256_AARCH64 ;; \
      *) echo "no pinned Docker engine for $arch" >&2; exit 1 ;; \
    esac \
 && curl -fsSL -o /tmp/docker.tgz "https://download.docker.com/linux/static/stable/$arch/docker-$DOCKER_ENGINE_VERSION.tgz" \
 && echo "$sha  /tmp/docker.tgz" | sha256sum -c - \
 && mkdir -p /opt/docker-engine \
 && tar -xzf /tmp/docker.tgz -C /opt/docker-engine --strip-components=1 \
 && rm /tmp/docker.tgz
ENV EMONOS_DOCKER_ENGINE_DIR=/opt/docker-engine

WORKDIR /workspace
