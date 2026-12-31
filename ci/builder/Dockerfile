# Host build environment for EmonOS Buildroot runs.
#
# This image holds only host tools. Buildroot builds the x86-64 and aarch64
# target toolchains itself, so do not install target compilers here.
#
# Update the base digest and UBUNTU_SNAPSHOT together, then review the diff of
# the resulting image before merging.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=UTC

# The base image has no CA bundle, and the snapshot service is HTTPS-only.
# Bootstrap ca-certificates from the base image's archive, then switch apt to a
# dated snapshot so later package versions stay fixed between rebuilds.
RUN apt-get update \
 && apt-get install --yes --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/*

ARG UBUNTU_SNAPSHOT=20261221T142114Z
RUN rm -f /etc/apt/sources.list.d/ubuntu.sources \
 && printf '%s\n' \
        'Types: deb' \
        "URIs: https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}" \
        'Suites: noble noble-updates noble-security' \
        'Components: main universe' \
        'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
        > /etc/apt/sources.list.d/ubuntu-snapshot.sources \
 && printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "5";\n' > /etc/apt/apt.conf.d/99snapshot

# Buildroot host requirements (see buildroot/support/dependencies) plus the
# host libraries needed by its kernel, EDK2 and GRUB builds, and the Docker CLI
# used by common/app/preload-images.sh.
RUN apt-get update \
 && apt-get install --yes --no-install-recommends \
        bash bc bison build-essential bzip2 cpio diffutils docker-cli file \
        findutils flex g++ gawk gcc git gzip libelf-dev libncurses-dev \
        libssl-dev make mtools patch perl python3 rsync sed tar unzip wget \
        which xz-utils \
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
 && wget -q -O /tmp/docker.tgz "https://download.docker.com/linux/static/stable/$arch/docker-$DOCKER_ENGINE_VERSION.tgz" \
 && echo "$sha  /tmp/docker.tgz" | sha256sum -c - \
 && mkdir -p /opt/docker-engine \
 && tar -xzf /tmp/docker.tgz -C /opt/docker-engine --strip-components=1 \
 && rm /tmp/docker.tgz
ENV EMONOS_DOCKER_ENGINE_DIR=/opt/docker-engine

WORKDIR /workspace
