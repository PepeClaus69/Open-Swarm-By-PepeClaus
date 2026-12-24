"""Small HTTP API for an OPEN-SWARM node."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import PROTOCOL_VERSION, __version__
from .dispatcher import OutboxDispatcher
from .identity import decode_key, request_signing_bytes, verify
from .store import Store

MAX_BODY = 256 * 1024


class RequestTooLarge(ValueError):
    """Raised before reading a request body above the configured limit."""



def _reject_json_constant(value: str):
    raise ValueError(f"invalid JSON constant: {value}")


def _json_bytes(value: object) -> bytes:
    return json.dumps(
        value, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def make_handler(store: Store, token: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "OPEN-SWARM/" + __version__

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
            return secrets.compare_digest(supplied, "Bearer " + token)

        def _authorized_peer(self) -> str | None:
            node_id = self.headers.get("X-OpenSwarm-Node", "")
            audience = self.headers.get("X-OpenSwarm-Audience", "")
            timestamp = self.headers.get("X-OpenSwarm-Timestamp", "")
            nonce = self.headers.get("X-OpenSwarm-Nonce", "")
            signature = self.headers.get("X-OpenSwarm-Signature", "")
            if (
                not node_id or audience != store.node_id() or not timestamp
                or not re.fullmatch(r"[0-9a-f]{32}", nonce)
            ):
                return None
            try:
                issued_at = int(timestamp)
            except ValueError:
                return None
            now = time.time()
            if abs(now - issued_at) > 300:
                return None
            peer = store.trusted_peer(node_id)
            if peer is None:
                return None
            try:
                public_key = decode_key(peer["public_key"])
                signature_bytes = decode_key(signature)
                message = request_signing_bytes(
                    self.command, self.path, audience, timestamp, nonce,
                    getattr(self, "_raw_body", b"")
                )
            except (ValueError, TypeError):
                return None
            if not verify(public_key, message, signature_bytes):
                return None
            if not store.accept_peer_nonce(node_id, nonce, now):
                return None
            return node_id

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid Content-Length")
            if length < 0 or length > MAX_BODY:
                raise RequestTooLarge("request body exceeds 256 KiB limit")
            raw = self.rfile.read(length)
            if not raw:
                return {}
            self._raw_body = raw
            value = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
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
                    **store.node_identity(), "protocol": PROTOCOL_VERSION,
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
            is_federation = self.path in ("/v1/federation/tasks", "/v1/federation/results")
            if not is_federation and not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            try:
                data = self._body()
            except RequestTooLarge as exc:
                return self._send(413, {"error": str(exc)})
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return self._send(400, {"error": str(exc)})
            if is_federation:
                authenticated_node = self._authorized_peer()
                if authenticated_node is None:
                    return self._send(401, {"error": "valid trusted-node signature required"})
                if self.path == "/v1/federation/results":
                    origin_task_id = data.get("origin_task_id")
                    remote_task_id = data.get("remote_task_id")
                    idempotency_key = data.get("idempotency_key")
                    error = data.get("error")
                    if not isinstance(origin_task_id, str) or not origin_task_id.strip() or len(origin_task_id) > 64:
                        return self._send(400, {"error": "origin_task_id must be a non-empty string (max 64)"})
                    if not isinstance(remote_task_id, str) or not remote_task_id.strip() or len(remote_task_id) > 128:
                        return self._send(400, {"error": "remote_task_id must be a non-empty string (max 128)"})
                    if idempotency_key != "result:" + origin_task_id:
                        return self._send(400, {"error": "invalid result idempotency key"})
                    status = data.get("status")
                    if status not in ("completed", "failed"):
                        return self._send(400, {"error": "status must be completed or failed"})
                    if error is not None and not isinstance(error, str):
                        return self._send(400, {"error": "error must be a string"})
                    if (status == "failed") != (error is not None):
                        return self._send(400, {"error": "failed results require an error; completed results must not include one"})
                    if status == "failed" and data.get("result") is not None:
                        return self._send(400, {"error": "failed results cannot include a result payload"})
                    origin = store.complete_origin(
                        origin_task_id, authenticated_node, remote_task_id,
                        result=data.get("result"), error=error,
                    )
                    if origin is None:
                        return self._send(409, {"error": "origin task is unknown or callback peer does not match"})
                    return self._send(200, origin)
                payload = data.get("payload")
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "payload must be a JSON object"})
                if len(_json_bytes(payload)) > MAX_BODY:
                    return self._send(413, {"error": "payload too large"})
                max_attempts = data.get("max_attempts", 3)
                if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= 20:
                    return self._send(400, {"error": "max_attempts must be between 1 and 20"})
                idempotency_key = data.get("idempotency_key")
                if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 128:
                    return self._send(400, {"error": "idempotency_key must be a non-empty string (max 128)"})
                origin_task_id = data.get("origin_task_id")
                if not isinstance(origin_task_id, str) or not origin_task_id.strip() or len(origin_task_id) > 64:
                    return self._send(400, {"error": "origin_task_id must be a non-empty string (max 64)"})
                payload["source_node"] = authenticated_node
                try:
                    task = store.create_task(
                        payload, max_attempts=max_attempts,
                        origin_node=authenticated_node, idempotency_key=idempotency_key,
                        origin_task_id=origin_task_id,
                    )
                except (TypeError, ValueError) as exc:
                    return self._send(400, {"error": str(exc)})
                return self._send(202, task)
            if self.path == "/v1/tasks":
                payload = data.get("payload")
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "payload must be a JSON object"})
                if len(_json_bytes(payload)) > MAX_BODY:
                    return self._send(413, {"error": "payload too large"})
                max_attempts = data.get("max_attempts", 3)
                if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= 20:
                    return self._send(400, {"error": "max_attempts must be between 1 and 20"})
                try:
                    task = store.create_task(payload, max_attempts=max_attempts)
                except (TypeError, ValueError) as exc:
                    return self._send(400, {"error": str(exc)})
                return self._send(201, task)
            if self.path == "/v1/tasks/claim":
                worker_id = data.get("worker_id")
                lease = data.get("lease_seconds", 60)
                if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
                    return self._send(400, {"error": "worker_id must be a non-empty string (max 128)"})
                if not isinstance(lease, int) or isinstance(lease, bool) or not 5 <= lease <= 3600:
                    return self._send(400, {"error": "lease_seconds must be between 5 and 3600"})
                return self._send(200, {"task": store.claim_task(worker_id, lease)})
            match = re.fullmatch(r"/v1/tasks/([0-9a-fA-F-]{36})/renew", self.path)
            if match:
                worker_id = data.get("worker_id")
                lease = data.get("lease_seconds", 60)
                if not isinstance(worker_id, str) or not worker_id.strip():
                    return self._send(400, {"error": "worker_id is required"})
                if not isinstance(lease, int) or isinstance(lease, bool) or not 5 <= lease <= 3600:
                    return self._send(400, {"error": "lease_seconds must be between 5 and 3600"})
                task = store.renew_task(match.group(1), worker_id, lease)
                return self._send(200, task) if task else self._send(409, {"error": "task lease is expired or not owned by this worker"})
            match = re.fullmatch(r"/v1/tasks/([0-9a-fA-F-]{36})/finish", self.path)
            if match:
                worker_id = data.get("worker_id")
                error = data.get("error")
                if not isinstance(worker_id, str) or not worker_id.strip():
                    return self._send(400, {"error": "worker_id is required"})
                if error is not None and not isinstance(error, str):
                    return self._send(400, {"error": "error must be a string"})
                try:
                    task = store.finish_task(
                        match.group(1), worker_id, result=data.get("result"), error=error
                    )
                except (TypeError, ValueError) as exc:
                    return self._send(400, {"error": str(exc)})
                return self._send(200, task) if task else self._send(409, {"error": "task is not running for this worker"})
            if self.path == "/v1/peers":
                url = data.get("url")
                name = data.get("name", url)
                if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                    return self._send(400, {"error": "peer url must start with http:// or https://"})
                if not isinstance(name, str) or not name.strip():
                    return self._send(400, {"error": "peer name must be a non-empty string"})
                node_id = data.get("node_id")
                public_key = data.get("public_key")
                try:
                    store.add_peer(url, name[:128], node_id=node_id, public_key=public_key)
                except ValueError as exc:
                    return self._send(400, {"error": str(exc)})
                peer = next((item for item in store.list_peers() if item["url"] == url.rstrip("/")), None)
                return self._send(201, {"peer": peer})
            return self._send(404, {"error": "not found"})

    return Handler


def serve(data_dir: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    token = os.environ.get("OPENSWARM_TOKEN") or None
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if host not in local_hosts and token is None:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
        if not is_loopback:
            raise ValueError("refusing non-loopback bind without OPENSWARM_TOKEN")
    store = Store(os.path.join(data_dir, "openswarm.sqlite3"))
    httpd = ThreadingHTTPServer((host, port), make_handler(store, token))
    stop_dispatcher = threading.Event()
    dispatcher = OutboxDispatcher(store)
    dispatcher_thread = threading.Thread(
        target=dispatcher.run_forever,
        args=(stop_dispatcher,),
        name="openswarm-outbox",
        daemon=True,
    )
    dispatcher_thread.start()
    print(f"OPEN-SWARM node {store.node_id()} listening on http://{host}:{port}")
    if token:
        print("Bearer-token authentication is enabled.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down OPEN-SWARM node...")
    finally:
        stop_dispatcher.set()
        dispatcher_thread.join(timeout=5)
        httpd.server_close()
