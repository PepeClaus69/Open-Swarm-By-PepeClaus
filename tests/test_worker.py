import unittest
from unittest.mock import Mock

from openswarm.worker import Worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.task = {
            "id": "task-123",
            "payload": {"kind": "example", "input": "hello"},
        }
        self.client.claim.return_value = {"task": self.task}

    def test_adapter_result_is_reported_to_node(self):
        adapter = Mock(return_value={"output": "HELLO"})
        worker = Worker(self.client, "worker-a", adapter)

        self.assertTrue(worker.run_once())

        adapter.assert_called_once_with(self.task["payload"])
        self.client.finish.assert_called_once_with(
            "task-123", "worker-a", result={"output": "HELLO"}
        )

    def test_adapter_failure_is_reported_as_task_failure(self):
        adapter = Mock(side_effect=RuntimeError("adapter failed"))
        worker = Worker(self.client, "worker-a", adapter)

        self.assertTrue(worker.run_once())

        args, kwargs = self.client.finish.call_args
        self.assertEqual(args[:2], ("task-123", "worker-a"))
        self.assertIn("RuntimeError: adapter failed", kwargs["error"])

    def test_long_task_renews_its_lease(self):
        import time
        self.client.renew.return_value = {"id": "task-123"}
        worker = Worker(
            self.client,
            "worker-a",
            lambda payload: (time.sleep(1.8) or {"ok": True}),
            lease_seconds=5,
        )

        self.assertTrue(worker.run_once())
        self.client.renew.assert_called_once_with("task-123", "worker-a", 5)
        self.client.finish.assert_called_once_with(
            "task-123", "worker-a", result={"ok": True}
        )

    def test_empty_queue_returns_false(self):
        self.client.claim.return_value = {"task": None}
        worker = Worker(self.client, "worker-a", lambda payload: payload)

        self.assertFalse(worker.run_once())
        self.client.finish.assert_not_called()

    def test_invalid_worker_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            Worker(self.client, " ", lambda payload: payload)
        with self.assertRaises(ValueError):
            Worker(self.client, "worker-a", lambda payload: payload, lease_seconds=4)
        with self.assertRaises(ValueError):
            Worker(self.client, "worker-a", lambda payload: payload, poll_interval=0)

    def test_run_forever_respects_max_tasks(self):
        self.client.claim.side_effect = [
            {"task": self.task},
            {"task": self.task},
        ]
        worker = Worker(self.client, "worker-a", lambda payload: {"ok": True})

        self.assertEqual(worker.run_forever(max_tasks=2), 2)
        self.assertEqual(self.client.finish.call_count, 2)


if __name__ == "__main__":
    unittest.main()
