"""Small HTTP API for an OPEN-SWARM node."""
from __future__ import annotations

import json
import os
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import PROTOCOL_VERSION, __version__
from .store import Store

MAX_BODY = 256 * 1024


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def make_handler(store: Store, token: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "OPEN-SWARM/" + __version__

        def log_message(self, fmt, *args):
            # Keep logs concise; deployments can wrap this handler for structured logging.
            super().log_message(fmt, *args)

        def _send(self, status: int, value: object) -> None:
            body = _json_bytes(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if not token:
                return True
            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + token
            return secrets.compare_digest(supplied, expected)

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid Content-Length")
            if length < 0 or length > MAX_BODY:
                raise ValueError("request body exceeds 256 KiB limit")
            raw = self.rfile.read(length)
            if not raw:
                return {}
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("JSON body must be an object")
            return value

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                return self._send(200, {
                    "ok": True, "protocol": PROTOCOL_VERSION, "version": __version__
                })
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if parsed.path == "/v1/node":
                return self._send(200, {
                    "node_id": store.node_id(), "protocol": PROTOCOL_VERSION,
                    "version": __version__,
                })
            if parsed.path == "/v1/tasks":
                query = parse_qs(parsed.query)
                try:
                    limit = min(max(int(query.get("limit", ["100"])[0]), 1), 500)
                except ValueError:
                    return self._send(400, {"error": "limit must be an integer"})
                return self._send(200, {"tasks": store.list_tasks(limit)})
            match = re.fullmatch(r"/v1/tasks/([0-9a-fA-F-]{36})", parsed.path)
            if match:
                task = store.get_task(match.group(1))
                return self._send(200, task) if task else self._send(404, {"error": "task not found"})
            if parsed.path == "/v1/peers":
                return self._send(200, {"peers": store.list_peers()})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            try:
                data = self._body()
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return self._send(400, {"error": str(exc)})
            if self.path == "/v1/tasks":
                payload = data.get("payload")
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "payload must be a JSON object"})
                if len(_json_bytes(payload)) > MAX_BODY:
                    return self._send(413, {"error": "payload too large"})
                task = store.create_task(payload)
                return self._send(201, task)
            if self.path == "/v1/tasks/claim":
                worker_id = data.get("worker_id")
                lease = data.get("lease_seconds", 60)
                if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
                    return self._send(400, {"error": "worker_id must be a non-empty string (max 128)"})
                if not isinstance(lease, int) or isinstance(lease, bool) or not 5 <= lease <= 3600:
                    return self._send(400, {"error": "lease_seconds must be between 5 and 3600"})
                task = store.claim_task(worker_id, lease)
                return self._send(200, {"task": task})
            match = re.fullmatch(r"/v1/tasks/([0-9a-fA-F-]{36})/finish", self.path)
            if match:
                worker_id = data.get("worker_id")
                if not isinstance(worker_id, str) or not worker_id:
                    return self._send(400, {"error": "worker_id is required"})
                task = store.finish_task(
                    match.group(1), worker_id, result=data.get("result"), error=data.get("error")
                )
                return self._send(200, task) if task else self._send(409, {"error": "task is not running for this worker"})
            if self.path == "/v1/peers":
                url = data.get("url")
                name = data.get("name", url)
                if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                    return self._send(400, {"error": "peer url must start with http:// or https://"})
                if not isinstance(name, str) or not name.strip():
                    return self._send(400, {"error": "peer name must be a non-empty string"})
                store.add_peer(url, name[:128])
                return self._send(201, {"peer": {"url": url.rstrip("/"), "name": name[:128]}})
            return self._send(404, {"error": "not found"})

    return Handler


def serve(data_dir: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    token = os.environ.get("OPENSWARM_TOKEN") or None
    store = Store(os.path.join(data_dir, "openswarm.sqlite3"))
    httpd = ThreadingHTTPServer((host, port), make_handler(store, token))
    print(f"OPEN-SWARM node {store.node_id()} listening on http://{host}:{port}")
    if token:
        print("Bearer-token authentication is enabled.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down OPEN-SWARM node...")
    finally:
        httpd.server_close()
