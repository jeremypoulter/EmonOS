# EmonOS supervisor

A small host-native daemon that exposes an allow-listed, token-authenticated API
on a Unix socket (`/run/emonos/supervisor.sock`).

This directory is self-contained so it can move to its own repository later:

- `emonos_supervisor/` is the package (standard library only, enforced by `tests/test_stdlib_only.py`); `pyproject.toml` describes it. It runs on the image's own `python3` (Debian snapshot or Buildroot package), so there is nothing extra to pin. A future third-party dependency goes in `pyproject.toml`, where Renovate's `pep621` manager tracks it, and is installed from a distro package or a pinned venv.
- `tests/` are host-only unit tests: `python -m pytest common/supervisor`, no image needed.
- The interface to the rest of EmonOS is the versioned socket API (`/v1/...`), the
  systemd unit `emonos-supervisor.service`, and `install.sh <target-root>`, which the
  image builds call. Nothing in the package reads other paths in the EmonOS repo.
- Repo-side wiring and on-target checks live in `tests/` at the repo root
  (`test_supervisor_wiring.py`, `test_supervisor_target.py`).

## Callers without the token (peer credentials)

The web container must not hold the per-device token. Instead the supervisor reads the caller's
uid from the kernel (`SO_PEERCRED`, which cannot be forged) and accepts a configured uid for
**read-only** operations only (`--peer-uid`, default 33 = `www-data` in the web image). Write
operations from such a caller get 403. A request that presents a wrong token is rejected and
never falls back to its peer identity. The socket is group-owned by that uid's gid (mode 0660)
so the container can connect. Assumes no user-namespace remapping of container uids. Every
call is audited with `by=token` or `by=peer`.

## Writes from the web container (admin session)

A peer caller cannot write on its uid alone. It must also forward the user's emoncms cookie in
`X-Emoncms-Cookie`; the supervisor asks emoncms itself (`--session-url`, default
`http://127.0.0.1/emonos/session`, served by the emoncms-emonos module) whether that cookie is an
admin session, and allows the write only if it answers `{"admin": true}`. Any error, a missing
cookie or an empty `--session-url` means 403. Audited as `by=session`. The token never enters the
web container.
