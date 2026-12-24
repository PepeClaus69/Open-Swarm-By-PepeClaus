import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from openswarm.client import NodeClient, NodeError
from openswarm.server import make_handler
from openswarm.store import Store
from openswarm.worker import Worker


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "node.sqlite3")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.store, "test-secret"))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def request(self, method, path, body=None, auth=True):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if auth:
            headers["Authorization"] = "Bearer test-secret"
        req = Request(self.base + path, data=data, headers=headers, method=method)
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())

    def test_health_is_public_and_reports_protocol(self):
        status, result = self.request("GET", "/health", auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(result["protocol"], "v1")

    def test_private_routes_require_token(self):
        with self.assertRaises(HTTPError) as raised:
            self.request("GET", "/v1/node", auth=False)
        self.assertEqual(raised.exception.code, 401)

    def test_submit_claim_and_finish(self):
        status, task = self.request("POST", "/v1/tasks", {"payload": {"description": "demo"}})
        self.assertEqual(status, 201)
        _, claimed = self.request("POST", "/v1/tasks/claim", {"worker_id": "test-worker"})
        self.assertEqual(claimed["task"]["id"], task["id"])
        status, finished = self.request(
            "POST", f"/v1/tasks/{task['id']}/finish",
            {"worker_id": "test-worker", "result": {"done": True}},
        )
        self.assertEqual(status, 200)
        self.assertEqual(finished["status"], "completed")

    def test_worker_executes_adapter_through_live_http_api(self):
        status, submitted = self.request(
            "POST", "/v1/tasks",
            {"payload": {"kind": "integration", "value": "real-http"}},
        )
        self.assertEqual(status, 201)
        seen = []
        worker = Worker(
            NodeClient(self.base, "test-secret"),
            worker_id="live-http-worker",
            adapter=lambda payload: seen.append(payload) or {"processed": payload["value"]},
            lease_seconds=5,
        )
        self.assertTrue(worker.run_once())
        self.assertEqual(seen, [{"kind": "integration", "value": "real-http"}])
        _, tasks = self.request("GET", "/v1/tasks")
        completed = next(item for item in tasks["tasks"] if item["id"] == submitted["id"])
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["result"], {"processed": "real-http"})

    def test_lease_renewal_requires_owner_and_live_lease(self):
        _, task = self.request("POST", "/v1/tasks", {"payload": {"description": "long task"}})
        _, claimed = self.request("POST", "/v1/tasks/claim", {"worker_id": "worker-a", "lease_seconds": 5})
        task_id = claimed["task"]["id"]
        with self.assertRaises(HTTPError) as wrong_owner:
            self.request("POST", f"/v1/tasks/{task_id}/renew", {"worker_id": "worker-b", "lease_seconds": 30})
        self.assertEqual(wrong_owner.exception.code, 409)
        status, renewed = self.request(
            "POST", f"/v1/tasks/{task_id}/renew",
            {"worker_id": "worker-a", "lease_seconds": 30},
        )
        self.assertEqual(status, 200)
        self.assertEqual(renewed["id"], task_id)
        self.assertGreaterEqual(renewed["lease_until"], claimed["task"]["lease_until"])

    def test_node_endpoint_exposes_public_identity_and_fingerprint(self):
        status, identity = self.request("GET", "/v1/node")
        self.assertEqual(status, 200)
        self.assertEqual(identity["key_type"], "Ed25519")
        self.assertEqual(len(identity["fingerprint"]), 64)
        self.assertEqual(identity["protocol"], "v1")

    def test_peer_registration_pins_remote_public_identity(self):
        peer_store = Store(Path(self.tmp.name) / "remote.sqlite3")
        remote = peer_store.node_identity()
        status, result = self.request(
            "POST", "/v1/peers",
            {
                "url": "https://peer.example", "name": "remote",
                "node_id": remote["node_id"], "public_key": remote["public_key"],
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["peer"]["fingerprint"], remote["fingerprint"])

    def test_signed_federation_accepts_only_a_pinned_node_key(self):
        remote_store = Store(Path(self.tmp.name) / "remote.sqlite3")
        remote_identity = remote_store.node_identity()
        self.store.add_peer(
            "https://remote.example", "remote",
            remote_identity["node_id"], remote_identity["public_key"],
        )
        signed_client = NodeClient(
            self.base,
            node_id=remote_identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        origin = self.store.create_origin("origin-api-1", remote_identity["node_id"], "api-accept")
        task = signed_client.submit_federated(
            {"description": "signed remote work"},
            idempotency_key="api-accept",
            origin_task_id=origin["origin_task_id"],
        )
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["payload"]["source_node"], remote_identity["node_id"])

    def test_signed_federation_idempotency_prevents_duplicate_tasks(self):
        remote_store = Store(Path(self.tmp.name) / "remote-idempotent.sqlite3")
        identity = remote_store.node_identity()
        self.store.add_peer(
            "https://remote-idempotent.example", "remote",
            identity["node_id"], identity["public_key"],
        )
        client = NodeClient(
            self.base, node_id=identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        origin = self.store.create_origin(
            "origin-idempotent", identity["node_id"], "stable-delivery-001"
        )
        first = client.submit_federated(
            {"description": "deliver once"}, idempotency_key="stable-delivery-001",
            origin_task_id=origin["origin_task_id"],
        )
        duplicate = client.submit_federated(
            {"description": "deliver once"}, idempotency_key="stable-delivery-001",
            origin_task_id=origin["origin_task_id"],
        )
        self.assertEqual(first["id"], duplicate["id"])
        self.assertEqual(len(self.store.list_tasks()), 1)

    def test_signed_federation_rejects_replayed_nonce(self):
        remote_store = Store(Path(self.tmp.name) / "remote-replay.sqlite3")
        identity = remote_store.node_identity()
        self.store.add_peer(
            "https://remote-replay.example", "remote",
            identity["node_id"], identity["public_key"],
        )
        client = NodeClient(
            self.base, node_id=identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        origin = self.store.create_origin(
            "origin-replay", identity["node_id"], "replay-key"
        )
        with patch("openswarm.client.secrets.token_hex", return_value="a" * 32):
            first = client.submit_federated(
                {"description": "first delivery"}, idempotency_key="replay-key",
                origin_task_id=origin["origin_task_id"],
            )
            self.assertEqual(first["status"], "queued")
            with self.assertRaises(NodeError):
                client.submit_federated(
                    {"description": "first delivery"}, idempotency_key="replay-key",
                    origin_task_id=origin["origin_task_id"],
                )

    def test_signed_federation_rejects_unknown_or_wrong_signing_key(self):
        remote_store = Store(Path(self.tmp.name) / "remote.sqlite3")
        remote_identity = remote_store.node_identity()
        unknown = NodeClient(
            self.base,
            node_id=remote_identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        unknown_origin = self.store.create_origin(
            "origin-untrusted", remote_identity["node_id"], "untrusted-key"
        )
        with self.assertRaises(NodeError):
            unknown.submit_federated(
                {"description": "untrusted"}, idempotency_key="untrusted-key",
                origin_task_id=unknown_origin["origin_task_id"],
            )

        self.store.add_peer(
            "https://remote.example", "remote",
            remote_identity["node_id"], remote_identity["public_key"],
        )
        impostor = Store(Path(self.tmp.name) / "impostor.sqlite3")
        forged = NodeClient(
            self.base,
            node_id=remote_identity["node_id"],
            signing_key=impostor.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        forged_origin = self.store.create_origin(
            "origin-forged", remote_identity["node_id"], "forged-key"
        )
        with self.assertRaises(NodeError):
            forged.submit_federated(
                {"description": "forged"}, idempotency_key="forged-key",
                origin_task_id=forged_origin["origin_task_id"],
            )

    def test_federated_idempotency_rejects_same_key_with_changed_payload(self):
        remote_store = Store(Path(self.tmp.name) / "remote-conflict.sqlite3")
        identity = remote_store.node_identity()
        self.store.add_peer(
            "https://remote-conflict.example", "remote",
            identity["node_id"], identity["public_key"],
        )
        client = NodeClient(
            self.base, node_id=identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        origin = self.store.create_origin(
            "origin-conflict", identity["node_id"], "conflict-key"
        )
        client.submit_federated(
            {"description": "original"}, idempotency_key="conflict-key",
            origin_task_id=origin["origin_task_id"],
        )
        with self.assertRaises(NodeError):
            client.submit_federated(
                {"description": "changed"}, idempotency_key="conflict-key",
                origin_task_id=origin["origin_task_id"],
            )

    def test_signed_result_callback_rejects_inconsistent_terminal_state(self):
        remote_store = Store(Path(self.tmp.name) / "remote-result.sqlite3")
        identity = remote_store.node_identity()
        self.store.add_peer(
            "https://remote-result.example", "remote",
            identity["node_id"], identity["public_key"],
        )
        client = NodeClient(
            self.base, node_id=identity["node_id"],
            signing_key=remote_store.private_key_bytes(),
            audience_node_id=self.store.node_id(),
        )
        origin = self.store.create_origin(
            "origin-result-invalid", identity["node_id"], "result-invalid-key"
        )
        with self.assertRaises(NodeError):
            client.submit_result({
                "origin_task_id": origin["origin_task_id"],
                "remote_task_id": "remote-task-1",
                "idempotency_key": "result:" + origin["origin_task_id"],
                "status": "completed",
                "error": "this must be rejected",
                "result": None,
            })
        self.assertEqual(
            self.store.get_origin(origin["origin_task_id"])["status"], "pending"
        )

    def test_peer_registration(self):
        status, result = self.request(
            "POST", "/v1/peers", {"url": "http://127.0.0.1:8766", "name": "test-peer"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["peer"]["name"], "test-peer")
        _, peers = self.request("GET", "/v1/peers")
        self.assertEqual(len(peers["peers"]), 1)

    def test_two_nodes_can_exchange_tasks(self):
        peer_tmp = tempfile.TemporaryDirectory()
        peer_store = Store(Path(peer_tmp.name) / "peer.sqlite3")
        peer_server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(peer_store, "test-secret")
        )
        peer_thread = threading.Thread(target=peer_server.serve_forever, daemon=True)
        peer_thread.start()
        try:
            peer_url = f"http://127.0.0.1:{peer_server.server_port}"
            local = NodeClient(self.base, "test-secret")
            remote = NodeClient(peer_url, "test-secret")
            local.add_peer(peer_url, "test-peer")
            task = remote.submit({
                "description": "cross-node task",
                "source_node": local.identity()["node_id"],
            })
            self.assertEqual(remote.tasks()["tasks"][0]["id"], task["id"])
            claimed = remote.claim("remote-worker")
            self.assertEqual(claimed["task"]["id"], task["id"])
        finally:
            peer_server.shutdown()
            peer_server.server_close()
            peer_thread.join(timeout=2)
            peer_tmp.cleanup()


    def test_task_retry_limit_is_configurable_and_validated(self):
        status, task = self.request(
            "POST", "/v1/tasks",
            {"payload": {"description": "bounded"}, "max_attempts": 4},
        )
        self.assertEqual(status, 201)
        self.assertEqual(task["max_attempts"], 4)
        self.assertEqual(task["attempts"], 0)
        with self.assertRaises(HTTPError) as invalid:
            self.request("POST", "/v1/tasks", {"payload": {}, "max_attempts": 21})
        self.assertEqual(invalid.exception.code, 400)

    def test_oversized_request_body_returns_413(self):
        request = Request(
            self.base + "/v1/tasks",
            data=b"x" * (256 * 1024 + 1),
            headers={
                "Authorization": "Bearer test-secret",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 413)

    def test_invalid_payload_is_rejected(self):
        with self.assertRaises(HTTPError) as raised:
            self.request("POST", "/v1/tasks", {"payload": "not-an-object"})
        self.assertEqual(raised.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
