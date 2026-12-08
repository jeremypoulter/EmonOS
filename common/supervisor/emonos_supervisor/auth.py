"""Per-device token. Created on first start, readable by root only."""

import hmac
import os
import secrets


def load_or_create_token(path):
    try:
        with open(path) as handle:
            token = handle.read().strip()
        if token:
            os.chmod(path, 0o600)
            return token
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    token = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)  # O_TRUNC keeps the mode of a pre-existing file
    with os.fdopen(fd, "w") as handle:
        handle.write(token + "\n")
    return token


def check(expected, header):
    """Constant-time check of an 'Authorization: Bearer <token>' header."""
    if not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), expected.encode())
