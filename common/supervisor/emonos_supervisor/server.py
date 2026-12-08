"""HTTP/1.1 over a Unix socket. Routes: GET /v1/operations, POST /v1/operations/<name>."""

import json
import logging
import os
import socketserver
from http.server import BaseHTTPRequestHandler

from . import API_VERSION, auth
from .registry import UnknownOperation

audit = logging.getLogger("emonos.supervisor.audit")
PREFIX = f"/{API_VERSION}/operations"
MAX_BODY = 64 * 1024


class _Handler(BaseHTTPRequestHandler):
    server_version = "emonos-supervisor"
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):  # audit log replaces access log
        pass

    def _reply(self, status, body, name="-"):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        audit.info("%s %s op=%s status=%d", self.command, self.path, name, status)

    def _authorised(self):
        return auth.check(self.server.token, self.headers.get("Authorization"))

    def do_GET(self):
        if not self._authorised():
            return self._reply(401, {"error": "unauthorised"})
        if self.path == PREFIX:
            return self._reply(200, {"api": API_VERSION, "operations": self.server.registry.names()})
        self._reply(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorised():
            return self._reply(401, {"error": "unauthorised"})
        if not self.path.startswith(PREFIX + "/"):
            return self._reply(404, {"error": "not found"})
        name = self.path[len(PREFIX) + 1:]
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= MAX_BODY:
                return self._reply(413, {"error": "body too large"}, name)
            raw = self.rfile.read(length) if length else b"{}"
            params = json.loads(raw or b"{}")
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
        except (ValueError, json.JSONDecodeError):
            return self._reply(400, {"error": "bad request"}, name)
        try:
            result = self.server.registry.call(name, params)
        except UnknownOperation:
            return self._reply(404, {"error": "unknown operation"}, name)
        except Exception:  # never leak internals to the caller
            audit.exception("operation %s failed", name)
            return self._reply(500, {"error": "operation failed"}, name)
        self._reply(200, {"result": result}, name)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, registry, token):
        self.registry = registry
        self.token = token
        if os.path.exists(path):
            os.unlink(path)
        old = os.umask(0o117)  # socket mode 0660: root and the socket's group
        try:
            super().__init__(path, _Handler)
        finally:
            os.umask(old)

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return  # client went away; nothing to report
        audit.exception("request handling failed")
