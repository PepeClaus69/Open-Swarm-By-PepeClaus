import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from openswarm.client import NodeClient
from openswarm.dispatcher import OutboxDispatcher
from openswarm.server import make_handler
from openswarm.store import Store


class FederationTests(unittest.TestCase):
    def test_signed_task_result_returns_to_origin_through_durable_outbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store_a = Store(root / "node-a" / "openswarm.sqlite3")
            store_b = Store(root / "node-b" / "openswarm.sqlite3")
            server_a = ThreadingHTTPServer(
                ("127.0.0.1", 0), make_handler(store_a, "token-a")
            )
            server_b = ThreadingHTTPServer(
                ("127.0.0.1", 0), make_handler(store_b, "token-b")
            )
            thread_a = threading.Thread(target=server_a.serve_forever, daemon=True)
            thread_b = threading.Thread(target=server_b.serve_forever, daemon=True)
            thread_a.start()
            thread_b.start()
            try:
                url_a = f"http://127.0.0.1:{server_a.server_port}"
                url_b = f"http://127.0.0.1:{server_b.server_port}"
                identity_a = store_a.node_identity()
                identity_b = store_b.node_identity()

                # Each node explicitly pins the other before signed federation.
                store_a.add_peer(url_b, "node-b", identity_b["node_id"], identity_b["public_key"])
                store_b.add_peer(url_a, "node-a", identity_a["node_id"], identity_a["public_key"])

                origin = store_a.create_origin(
                    "origin-task-001", identity_b["node_id"], "delivery-001"
                )
                sender = NodeClient(
                    url_b,
                    node_id=identity_a["node_id"],
                    signing_key=store_a.private_key_bytes(),
                    audience_node_id=identity_b["node_id"],
                )
                remote_task = sender.submit_federated(
                    {"description": "complete and return this task"},
                    idempotency_key="delivery-001",
                    origin_task_id=origin["origin_task_id"],
                )
                self.assertEqual(remote_task["origin_node"], identity_a["node_id"])
                self.assertEqual(remote_task["origin_task_id"], origin["origin_task_id"])

                claimed = store_b.claim_task("worker-b")
                self.assertEqual(claimed["id"], remote_task["id"])
                finished = store_b.finish_task(
                    remote_task["id"], "worker-b", result={"answer": 42}
                )
                self.assertEqual(finished["status"], "completed")
                self.assertEqual(len(store_b.list_due_outbox()), 1)

                dispatcher = OutboxDispatcher(store_b, poll_interval=0.05)
                self.assertEqual(dispatcher.dispatch_once(), 1)

                returned = store_a.get_origin(origin["origin_task_id"])
                self.assertEqual(returned["status"], "completed")
                self.assertEqual(returned["remote_task_id"], remote_task["id"])
                self.assertEqual(returned["result"], {"answer": 42})
                self.assertEqual(store_b.list_due_outbox(), [])
                with store_b._connect() as db:
                    status = db.execute(
                        "SELECT status FROM federation_outbox"
                    ).fetchone()["status"]
                self.assertEqual(status, "delivered")
            finally:
                server_a.shutdown()
                server_b.shutdown()
                server_a.server_close()
                server_b.server_close()
                thread_a.join(timeout=2)
                thread_b.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
