import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openswarm.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "node.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_node_identity_is_stable(self):
        self.assertEqual(self.store.node_id(), self.store.node_id())

    def test_task_identity_and_result_outbox_survive_store_reopen(self):
        identity_before = self.store.node_identity()
        task = self.store.create_task(
            {"operation": "durability-check"},
            origin_node="origin-node",
            idempotency_key="durability-key",
            origin_task_id="origin-durable-001",
        )
        claimed = self.store.claim_task("durability-worker")
        self.assertEqual(claimed["id"], task["id"])
        completed = self.store.finish_task(
            task["id"], "durability-worker", result={"persisted": True}
        )
        self.assertEqual(completed["status"], "completed")

        reopened = Store(self.store.path)
        self.assertEqual(reopened.node_identity(), identity_before)
        persisted = reopened.get_task(task["id"])
        self.assertEqual(persisted["status"], "completed")
        self.assertEqual(persisted["result"], {"persisted": True})
        outbox = reopened.list_outbox()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["payload"]["origin_task_id"], "origin-durable-001")
        self.assertEqual(outbox[0]["status"], "pending")

    def test_task_lifecycle_and_worker_ownership(self):
        task = self.store.create_task({"description": "hello"})
        claimed = self.store.claim_task("worker-a", 30)
        self.assertEqual(claimed["id"], task["id"])
        self.assertIsNone(self.store.finish_task(task["id"], "worker-b", result={"ok": True}))
        finished = self.store.finish_task(task["id"], "worker-a", result={"ok": True})
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["result"], {"ok": True})

    def test_failure_state(self):
        task = self.store.create_task({"description": "fail"})
        self.store.claim_task("worker-a")
        finished = self.store.finish_task(task["id"], "worker-a", error="expected failure")
        self.assertEqual(finished["status"], "failed")
        self.assertEqual(finished["error"], "expected failure")

    def test_expired_lease_can_be_reclaimed(self):
        task = self.store.create_task({"description": "lease"})
        self.store.claim_task("worker-a", 30)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        reclaimed = self.store.claim_task("worker-b", 30)
        self.assertEqual(reclaimed["id"], task["id"])
        self.assertEqual(reclaimed["claimed_by"], "worker-b")

    def test_concurrent_claims_do_not_duplicate_a_task(self):
        task = self.store.create_task({"description": "one worker only"})
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(lambda n: self.store.claim_task(f"worker-{n}"), range(8)))
        winners = [claim for claim in claims if claim is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["id"], task["id"])

    def test_live_task_lease_can_be_renewed_only_by_owner(self):
        task = self.store.create_task({"description": "long-running"})
        claimed = self.store.claim_task("worker-a", 30)
        self.assertEqual(claimed["id"], task["id"])
        self.assertIsNone(self.store.renew_task(task["id"], "worker-b", 30))
        renewed = self.store.renew_task(task["id"], "worker-a", 45)
        self.assertEqual(renewed["claimed_by"], "worker-a")
        self.assertGreaterEqual(renewed["lease_until"], claimed["lease_until"])

    def test_expired_lease_cannot_be_resurrected(self):
        task = self.store.create_task({"description": "expired"})
        self.store.claim_task("worker-a", 30)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        self.assertIsNone(self.store.renew_task(task["id"], "worker-a", 30))


    def test_expired_worker_cannot_finish_after_lease_lapses(self):
        task = self.store.create_task({"description": "stale worker"})
        self.store.claim_task("worker-a", 5)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        self.assertIsNone(self.store.finish_task(task["id"], "worker-a", result={"late": True}))

    def test_expired_leases_are_retried_then_exhausted(self):
        task = self.store.create_task({"description": "crash recovery"}, max_attempts=2)
        first = self.store.claim_task("worker-a", 5)
        self.assertEqual(first["attempts"], 1)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        second = self.store.claim_task("worker-b", 5)
        self.assertEqual(second["attempts"], 2)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        self.assertIsNone(self.store.claim_task("worker-c", 5))
        dead = self.store.get_task(task["id"])
        self.assertEqual(dead["status"], "failed")
        self.assertEqual(dead["attempts"], 2)
        self.assertIn("maximum attempts exhausted", dead["error"])

    def test_attempt_limit_validation(self):
        with self.assertRaises(ValueError):
            self.store.create_task({"x": 1}, max_attempts=0)
        task = self.store.create_task({"x": 1}, max_attempts=7)
        self.assertEqual(task["max_attempts"], 7)
        self.assertEqual(task["attempts"], 0)

    def test_existing_database_schema_is_upgraded_in_place(self):
        legacy_path = Path(self.tmp.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')), created_at REAL NOT NULL, updated_at REAL NOT NULL, claimed_by TEXT, lease_until REAL, result TEXT, error TEXT)")
            db.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE peers (url TEXT PRIMARY KEY, name TEXT NOT NULL, added_at REAL NOT NULL)")
        upgraded = Store(legacy_path)
        with sqlite3.connect(legacy_path) as db:
            names = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        self.assertTrue({"attempts", "max_attempts", "available_at", "origin_node", "idempotency_key"}.issubset(names))
        self.assertTrue(upgraded.node_id())
        peer_names = {row[1] for row in sqlite3.connect(legacy_path).execute("PRAGMA table_info(peers)")}
        self.assertTrue({"node_id", "public_key", "fingerprint"}.issubset(peer_names))
        self.assertEqual(upgraded.node_identity()["key_type"], "Ed25519")
    def test_node_ed25519_identity_is_stable_and_unique_per_store(self):
        first = self.store.node_identity()
        second = self.store.node_identity()
        other = Store(Path(self.tmp.name) / "other.sqlite3").node_identity()
        reopened = Store(self.store.path).node_identity()
        self.assertEqual(first, second)
        self.assertEqual(first, reopened)
        self.assertEqual(first["key_type"], "Ed25519")
        self.assertEqual(len(first["fingerprint"]), 64)
        self.assertNotEqual(first["public_key"], other["public_key"])

    def test_peer_public_key_is_pinned_with_fingerprint(self):
        other = Store(Path(self.tmp.name) / "peer.sqlite3").node_identity()
        self.store.add_peer(
            "https://peer.example", "peer", other["node_id"], other["public_key"]
        )
        peer = self.store.list_peers()[0]
        self.assertEqual(peer["node_id"], other["node_id"])
        self.assertEqual(peer["fingerprint"], other["fingerprint"])

    def test_peer_urls_must_be_origin_urls_without_credentials(self):
        for url in (
            "ftp://peer.example",
            "http://user:secret@peer.example",
            "http://peer.example/admin",
            "http://peer.example/?token=secret",
            "http://peer.example/#fragment",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    self.store.add_peer(url, "invalid")

    def test_peer_request_nonce_cannot_be_reused(self):
        self.assertTrue(self.store.accept_peer_nonce("node-a", "nonce-1", 1000.0))
        self.assertFalse(self.store.accept_peer_nonce("node-a", "nonce-1", 1001.0))
        self.assertTrue(self.store.accept_peer_nonce("node-b", "nonce-1", 1001.0))

    def test_federated_idempotency_key_returns_existing_task(self):
        first = self.store.create_task(
            {"value": "original"}, origin_node="node-a", idempotency_key="delivery-1"
        )
        duplicate = self.store.create_task(
            {"value": "original"}, origin_node="node-a", idempotency_key="delivery-1"
        )
        with self.assertRaisesRegex(ValueError, "different payload"):
            self.store.create_task(
                {"value": "changed"}, origin_node="node-a", idempotency_key="delivery-1"
            )
        with self.assertRaisesRegex(ValueError, "different payload"):
            self.store.create_task(
                {"value": "original"}, max_attempts=4,
                origin_node="node-a", idempotency_key="delivery-1"
            )
        with self.assertRaisesRegex(ValueError, "different payload"):
            self.store.create_task(
                {"value": "original"}, origin_node="node-a",
                idempotency_key="delivery-1", origin_task_id="different-origin"
            )
        other_origin = self.store.create_task(
            {"value": "separate"}, origin_node="node-b", idempotency_key="delivery-1"
        )
        self.assertEqual(first["id"], duplicate["id"])
        self.assertEqual(duplicate["payload"], {"value": "original"})
        self.assertNotEqual(first["id"], other_origin["id"])

    def test_origin_creation_is_idempotent_and_peer_scoped(self):
        first = self.store.create_origin("origin-1", "peer-a", "key-1")
        retry = self.store.create_origin("origin-2", "peer-a", "key-1")
        self.assertEqual(first["origin_task_id"], retry["origin_task_id"])
        with self.assertRaises(ValueError):
            self.store.create_origin("origin-3", "peer-b", "key-1")
        self.assertEqual(len(self.store.list_origins()), 1)

    def test_outbox_retries_with_backoff_then_dead_letters(self):
        now = time.time()
        with self.store._connect() as db:
            db.execute(
                """INSERT INTO federation_outbox(
                    destination_node,origin_task_id,remote_task_id,idempotency_key,
                    payload,attempts,next_attempt_at,status,created_at
                ) VALUES(?,?,?,?,?,0,?,'pending',?)""",
                ("peer-a", "origin-1", "remote-1", "result:origin-1", "{}", now, now),
            )
        self.store.mark_outbox_retry(1, "network down", max_attempts=2)
        with self.store._connect() as db:
            row = db.execute("SELECT * FROM federation_outbox WHERE id=1").fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertGreater(row["next_attempt_at"], now)
        self.store.mark_outbox_retry(1, "still down", max_attempts=2)
        with self.store._connect() as db:
            row = db.execute("SELECT * FROM federation_outbox WHERE id=1").fetchone()
        self.assertEqual(row["status"], "dead")
        self.assertEqual(row["attempts"], 2)
        self.assertTrue(self.store.requeue_outbox(1))
        with self.store._connect() as db:
            row = db.execute("SELECT * FROM federation_outbox WHERE id=1").fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 0)
        self.assertFalse(self.store.requeue_outbox(999))

    def test_exhausted_remote_lease_emits_failure_callback(self):
        task = self.store.create_task(
            {"job": "crash"},
            max_attempts=1,
            origin_node="origin-node",
            idempotency_key="crash-key",
            origin_task_id="origin-task",
        )
        self.store.claim_task("worker-a", 5)
        with self.store._connect() as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
        self.assertIsNone(self.store.claim_task("worker-b", 5))
        outbox = self.store.list_outbox()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["payload"]["status"], "failed")
        self.assertIn("maximum attempts exhausted", outbox[0]["payload"]["error"])

    def test_origin_result_requires_expected_peer_and_is_idempotent(self):
        origin = self.store.create_origin("origin-safe", "peer-a", "safe-key")
        self.assertIsNone(
            self.store.complete_origin(
                origin["origin_task_id"], "peer-b", "remote-task",
                result={"ok": True},
            )
        )
        first = self.store.complete_origin(
            origin["origin_task_id"], "peer-a", "remote-task",
            result={"ok": True},
        )
        duplicate = self.store.complete_origin(
            origin["origin_task_id"], "peer-a", "remote-task",
            result={"ok": True},
        )
        self.assertEqual(first["status"], "completed")
        self.assertEqual(duplicate["result"], {"ok": True})
        self.assertIsNone(
            self.store.complete_origin(
                origin["origin_task_id"], "peer-a", "different-task",
                result={"ok": False},
            )
        )

    def test_peer_upsert(self):
        self.store.add_peer("http://127.0.0.1:8766/", "peer")
        self.store.add_peer("http://127.0.0.1:8766", "renamed")
        peers = self.store.list_peers()
        self.assertEqual(len(peers), 1)
        self.assertEqual(peers[0]["name"], "renamed")


if __name__ == "__main__":
    unittest.main()
