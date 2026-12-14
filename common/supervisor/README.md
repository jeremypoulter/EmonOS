# EmonOS supervisor

A small host-native daemon that exposes an allow-listed, token-authenticated API
on a Unix socket (`/run/emonos/supervisor.sock`).

This directory is self-contained so it can move to its own repository later:

- `emonos_supervisor/` is the package (standard library only); `pyproject.toml` describes it.
- `tests/` are host-only unit tests: `python -m pytest common/supervisor`, no image needed.
- The interface to the rest of EmonOS is the versioned socket API (`/v1/...`), the
  systemd unit `emonos-supervisor.service`, and `install.sh <target-root>`, which the
  image builds call. Nothing in the package reads other paths in the EmonOS repo.
- Repo-side wiring and on-target checks live in `tests/` at the repo root
  (`test_supervisor_wiring.py`, `test_supervisor_target.py`).
