"""Per-device token. Created on first start, readable by root only."""

import hmac
import json
import os
import secrets
import socket
import struct
import urllib.request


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


def peer_uid(sock):
    """Kernel-reported uid of the process at the other end of a Unix socket (SO_PEERCRED).

    The caller cannot forge this, so no secret has to be placed in a container. A container
    process keeps its own uid on the host unless user namespaces remap it.
    """
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", creds)[1]


def emoncms_admin_check(url, timeout=5):
    """Build a session check: ask emoncms itself whether a cookie is an admin session.

    The supervisor never parses sessions; emoncms answers {"admin": true} at `url`
    (a loopback URL, so the cookie goes nowhere else).
    """
    def check(cookie):
        request = urllib.request.Request(url, headers={"Cookie": cookie})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response).get("admin") is True
    return check
