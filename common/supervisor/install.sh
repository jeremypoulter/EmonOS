#!/bin/sh
# Install the supervisor into a target root. Shared by the Buildroot and Debian builds.
set -eu
target=${1:?missing target directory}
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
dest="$target/usr/lib/emonos/supervisor"
rm -rf "$dest"
mkdir -p "$dest" "$target/usr/libexec" "$target/etc/systemd/system/multi-user.target.wants"
cp -r "$here/emonos_supervisor" "$dest/"
find "$dest" -name __pycache__ -prune -exec rm -rf {} +
cat > "$target/usr/libexec/emonos-supervisor" <<'LAUNCH'
#!/bin/sh
PYTHONPATH=/usr/lib/emonos/supervisor exec python3 -m emonos_supervisor "$@"
LAUNCH
chmod 755 "$target/usr/libexec/emonos-supervisor"
install -m 644 "$here/emonos-supervisor.service" "$target/etc/systemd/system/emonos-supervisor.service"
ln -sf ../emonos-supervisor.service "$target/etc/systemd/system/multi-user.target.wants/emonos-supervisor.service"
