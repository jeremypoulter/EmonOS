"""HTTP/1.1 over a Unix socket. Routes: GET /v1/operations, POST /v1/operations/<name>."""

import json
import logging
import os
import socketserver
import time
from http.server import BaseHTTPRequestHandler

from . import API_VERSION, auth
from .registry import InvalidParams, UnknownOperation

audit = logging.getLogger("emonos.supervisor.audit")
PREFIX = f"/{API_VERSION}/operations"
MAX_BODY = 64 * 1024
BODY_DEADLINE = 10  # seconds for a whole request body


class _Handler(BaseHTTPRequestHandler):
    server_version = "emonos-supervisor"
    protocol_version = "HTTP/1.1"
    timeout = 10  # seconds; a stalled or partial request cannot hold a thread forever

    def log_message(self, *_args):  # audit log replaces access log
        pass

    def _reply(self, status, body, name="-"):
        data = json.dumps(body).encode()
        audit.info("%s %s op=%s status=%d by=%s", self.command, self.path, name, status,
                   getattr(self, "principal", None) or "-")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error(self, code, message=None, explain=None):
        # Inherited dispatch/parser rejections (501, 400, 414...) are audited too.
        audit.info("%s %s op=- status=%d", getattr(self, "command", "-"), getattr(self, "path", "-"), code)
        self.close_connection = True
        super().send_error(code, message, explain)

    def _read_body(self, length):
        """Read exactly `length` bytes within BODY_DEADLINE seconds in total.

        The socket timeout only bounds the gap between bytes; a slow trickle
        would otherwise hold a thread indefinitely. Raises OSError on expiry.
        """
        deadline = time.monotonic() + BODY_DEADLINE
        chunks, remaining = [], length
        try:
            while remaining:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("body deadline")
                self.connection.settimeout(left)
                chunk = self.rfile.read1(remaining) if hasattr(self.rfile, "read1") else self.rfile.read(remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
        finally:
            self.connection.settimeout(self.timeout)
        return b"".join(chunks)

    def _reject(self, status, body, name="-"):
        # Drain a small unread body so the client can finish sending and the
        # connection stays usable; otherwise close it.
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if 0 < length <= MAX_BODY:
            try:
                if len(self._read_body(length)) != length:
                    self.close_connection = True  # client stopped short
            except OSError:  # timeout: partial body; audit the rejection and drop the connection
                self.close_connection = True
                audit.info("%s %s op=%s status=%d drain=timeout", self.command, self.path, name, status)
                return
        elif length != 0:
            self.close_connection = True
        self._reply(status, body, name)

    def _principal(self):
        """'token' (full access), 'peer' (a listed uid, read-only) or None."""
        header = self.headers.get("Authorization")
        if header:  # a presented credential must be right; never fall back to the peer
            return "token" if auth.check(self.server.token, header) else None
        try:
            if auth.peer_uid(self.request) in self.server.peer_uids:
                return "peer"
        except OSError:
            pass
        return None

    def _admin_session(self):
        cookie = self.headers.get("X-Emoncms-Cookie")
        check = self.server.session_check
        if not cookie or check is None:
            return False
        try:
            return bool(check(cookie))
        except Exception:  # emoncms down or odd reply: deny
            audit.warning("session check failed")
            return False

    def do_GET(self):
        self.principal = self._principal()
        if not self.principal:
            return self._reply(401, {"error": "unauthorised"})
        if self.path == PREFIX:
            return self._reply(200, {"api": API_VERSION, "operations": self.server.registry.names()})
        self._reply(404, {"error": "not found"})

    def do_POST(self):
        self.principal = self._principal()
        if not self.principal:
            return self._reject(401, {"error": "unauthorised"})
        if not self.path.startswith(PREFIX + "/"):
            return self._reject(404, {"error": "not found"})
        name = self.path[len(PREFIX) + 1:]
        if self.principal == "peer":
            try:
                writes = self.server.registry.get(name).kind != "read"
            except UnknownOperation:
                writes = False  # reported as unknown below
            if writes:
                # A write from the web container needs a live emoncms admin session.
                if not self._admin_session():
                    return self._reject(403, {"error": "forbidden"}, name)
                self.principal = "session"
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= MAX_BODY:
                return self._reject(413, {"error": "body too large"}, name)
            raw = self._read_body(length) if length else b"{}"
            params = json.loads(raw or b"{}")
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
        except (ValueError, RecursionError):
            self.close_connection = True  # framing may be unreliable after a bad request
            return self._reply(400, {"error": "bad request"}, name)
        try:
            result = self.server.registry.call(name, params)
        except UnknownOperation:
            return self._reply(404, {"error": "unknown operation"}, name)
        except InvalidParams as error:
            return self._reply(400, {"error": f"invalid parameters: {error}"}, name)
        except Exception:  # never leak internals to the caller
            audit.exception("operation %s failed", name)
            return self._reply(500, {"error": "operation failed"}, name)
        self._reply(200, {"result": result}, name)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, registry, token, peer_uids=(), socket_gid=None, session_check=None):
        self.registry = registry
        self.session_check = session_check  # fn(cookie) -> bool: is it an emoncms admin session
        self.token = token
        self.peer_uids = frozenset(peer_uids)  # callers trusted for read-only operations
        if os.path.exists(path):
            os.unlink(path)
        old = os.umask(0o117)  # socket mode 0660: root and the socket's group
        try:
            super().__init__(path, _Handler)
        finally:
            os.umask(old)
        if socket_gid is not None:  # let that group connect; access is still decided per request
            os.chown(path, -1, socket_gid)

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, TimeoutError)):
            return  # client went away; nothing to report
        audit.exception("request handling failed")
