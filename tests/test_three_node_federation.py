"""Three-node federation integration: A delegates to B, B delegates to C."""
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from openswarm.client import NodeClient
from openswarm.dispatcher import OutboxDispatcher
from openswarm.server import make_handler
from openswarm.store import Store


class ThreeNodeFederationTests(unittest.TestCase):
    def test_three_independent_nodes_complete_nested_federated_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stores = {
                name: Store(root / name / "openswarm.sqlite3")
                for name in ("node-a", "node-b", "node-c")
            }
            servers = {
                name: ThreadingHTTPServer(
                    ("127.0.0.1", 0), make_handler(store, "token-" + name)
                )
                for name, store in stores.items()
            }
            threads = [
                threading.Thread(target=server.serve_forever, daemon=True)
                for server in servers.values()
            ]
            for thread in threads:
                thread.start()

            def url(name):
                return f"http://127.0.0.1:{servers[name].server_port}"

            def signed_client(source, destination):
                return NodeClient(
                    url(destination),
                    node_id=stores[source].node_id(),
                    signing_key=stores[source].private_key_bytes(),
                    audience_node_id=stores[destination].node_id(),
                )

            try:
                # Explicit trust is directional; each callback path is pinned.
                for left, right in (("node-a", "node-b"), ("node-b", "node-a"),
                                    ("node-b", "node-c"), ("node-c", "node-b")):
                    identity = stores[right].node_identity()
                    stores[left].add_peer(
                        url(right), right, identity["node_id"], identity["public_key"]
                    )

                # A delegates one task to B.
                origin_a = stores["node-a"].create_origin(
                    "origin-a-001", stores["node-b"].node_id(), "a-to-b-001"
                )
                task_b = signed_client("node-a", "node-b").submit_federated(
                    {"description": "coordinate downstream work"},
                    idempotency_key="a-to-b-001",
                    origin_task_id=origin_a["origin_task_id"],
                )
                self.assertEqual(task_b["origin_node"], stores["node-a"].node_id())

                # B is an independent worker and delegates a subtask to C.
                claimed_b = stores["node-b"].claim_task("worker-b")
                self.assertEqual(claimed_b["id"], task_b["id"])
                origin_b = stores["node-b"].create_origin(
                    "origin-b-001", stores["node-c"].node_id(), "b-to-c-001"
                )
                task_c = signed_client("node-b", "node-c").submit_federated(
                    {"description": "perform downstream computation"},
                    idempotency_key="b-to-c-001",
                    origin_task_id=origin_b["origin_task_id"],
                )
                claimed_c = stores["node-c"].claim_task("worker-c")
                self.assertEqual(claimed_c["id"], task_c["id"])
                stores["node-c"].finish_task(
                    task_c["id"], "worker-c", result={"downstream": "complete"}
                )

                # C returns its result to B using a signed durable callback.
                self.assertEqual(OutboxDispatcher(stores["node-c"]).dispatch_once(), 1)
                result_b = stores["node-b"].get_origin(origin_b["origin_task_id"])
                self.assertEqual(result_b["status"], "completed")
                self.assertEqual(result_b["result"], {"downstream": "complete"})

                # B completes its own leased task; A receives B's correlated result.
                stores["node-b"].finish_task(
                    task_b["id"], "worker-b",
                    result={"coordinator": "node-b", "child_result": result_b["result"]},
                )
                self.assertEqual(OutboxDispatcher(stores["node-b"]).dispatch_once(), 1)
                result_a = stores["node-a"].get_origin(origin_a["origin_task_id"])
                self.assertEqual(result_a["status"], "completed")
                self.assertEqual(
                    result_a["result"],
                    {"coordinator": "node-b", "child_result": {"downstream": "complete"}},
                )
                self.assertEqual(stores["node-c"].list_outbox()[0]["status"], "delivered")
                self.assertEqual(stores["node-b"].list_outbox()[0]["status"], "delivered")
            finally:
                for server in servers.values():
                    server.shutdown()
                    server.server_close()
                for thread in threads:
                    thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
