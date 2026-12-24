"""HTTP client helpers for communicating with OPEN-SWARM nodes."""
from __future__ import annotations

import json
import secrets
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .identity import encode_key, request_signing_bytes, sign


class NodeError(RuntimeError):
    pass


class NodeClient:
    def __init__(
        self,
        url: str,
        token: str | None = None,
        timeout: float = 5.0,
        *,
        node_id: str | None = None,
        signing_key: bytes | None = None,
        audience_node_id: str | None = None,
    ):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.node_id = node_id
        self.signing_key = signing_key
        self.audience_node_id = audience_node_id
        if (node_id is None) != (signing_key is None):
            raise ValueError("node_id and signing_key must be supplied together")

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        signed: bool = False,
    ):
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(
                body, separators=(",", ":"), ensure_ascii=False, sort_keys=True, allow_nan=False
            ).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if signed:
            if self.node_id is None or self.signing_key is None or self.audience_node_id is None:
                raise NodeError("signed peer request requires local identity and target node ID")
            timestamp = str(int(time.time()))
            nonce = secrets.token_hex(16)
            message = request_signing_bytes(
                method, path, self.audience_node_id, timestamp, nonce, data or b""
            )
            headers["X-OpenSwarm-Node"] = self.node_id
            headers["X-OpenSwarm-Audience"] = self.audience_node_id
            headers["X-OpenSwarm-Timestamp"] = timestamp
            headers["X-OpenSwarm-Nonce"] = nonce
            headers["X-OpenSwarm-Signature"] = encode_key(sign(self.signing_key, message))
        request = Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise NodeError(f"node returned HTTP {exc.code}: {detail}") from exc
        except (URLError, TimeoutError) as exc:
            raise NodeError(f"could not reach node {self.url}: {exc}") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NodeError("node returned an invalid JSON response") from exc

    def health(self):
        return self.request("GET", "/health")

    def identity(self):
        return self.request("GET", "/v1/node")

    def submit(self, payload: dict, max_attempts: int = 3):
        return self.request(
            "POST",
            "/v1/tasks",
            {"payload": payload, "max_attempts": max_attempts},
        )

    def submit_federated(
        self, payload: dict, max_attempts: int = 3, *,
        idempotency_key: str | None = None, origin_task_id: str,
    ):
        key = idempotency_key or str(uuid.uuid4())
        origin_id = origin_task_id
        return self.request(
            "POST",
            "/v1/federation/tasks",
            {
                "payload": payload,
                "max_attempts": max_attempts,
                "idempotency_key": key,
                "origin_task_id": origin_id,
            },
            signed=True,
        )

    def submit_result(self, payload: dict):
        return self.request(
            "POST", "/v1/federation/results", payload, signed=True,
        )

    def tasks(self):
        return self.request("GET", "/v1/tasks")

    def claim(self, worker_id: str, lease_seconds: int = 60):
        return self.request(
            "POST",
            "/v1/tasks/claim",
            {"worker_id": worker_id, "lease_seconds": lease_seconds},
        )

    def renew(self, task_id: str, worker_id: str, lease_seconds: int = 60):
        return self.request(
            "POST",
            f"/v1/tasks/{task_id}/renew",
            {"worker_id": worker_id, "lease_seconds": lease_seconds},
        )

    def finish(self, task_id: str, worker_id: str, *, result=None, error=None):
        body = {"worker_id": worker_id}
        if error is not None:
            body["error"] = error
        elif result is not None:
            body["result"] = result
        return self.request("POST", f"/v1/tasks/{task_id}/finish", body)

    def peers(self):
        return self.request("GET", "/v1/peers")

    def add_peer(
        self,
        url: str,
        name: str | None = None,
        *,
        node_id: str | None = None,
        public_key: str | None = None,
    ):
        body = {"url": url, "name": name or url}
        if node_id is not None:
            body["node_id"] = node_id
        if public_key is not None:
            body["public_key"] = public_key
        return self.request("POST", "/v1/peers", body)
