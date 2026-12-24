"""Provider-neutral worker loop for executing claimed OPEN-SWARM tasks."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .client import NodeClient

TaskAdapter = Callable[[dict[str, Any]], Any]


class Worker:
    """Poll a node, execute tasks through a caller-supplied adapter, and report results.

    The adapter is deliberately injected by the operator. OPEN-SWARM does not
    execute payloads as code, invoke a model provider, or grant tools by default.
    """

    def __init__(
        self,
        client: NodeClient,
        worker_id: str,
        adapter: TaskAdapter,
        *,
        lease_seconds: int = 60,
        poll_interval: float = 1.0,
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id must be a non-empty string")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        if poll_interval < 0.05:
            raise ValueError("poll_interval must be at least 0.05 seconds")
        if not callable(adapter):
            raise TypeError("adapter must be callable")
        self.client = client
        self.worker_id = worker_id
        self.adapter = adapter
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval

    def run_once(self) -> bool:
        """Execute one available task. Return False when the queue is empty."""
        response = self.client.claim(self.worker_id, self.lease_seconds)
        task = response.get("task") if isinstance(response, dict) else None
        if task is None:
            return False
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("node returned a claimed task without a valid id")

        stop_heartbeat = threading.Event()
        lease_lost = threading.Event()

        def keep_lease_alive() -> None:
            interval = max(1.0, self.lease_seconds / 3)
            while not stop_heartbeat.wait(interval):
                try:
                    renewed = self.client.renew(task_id, self.worker_id, self.lease_seconds)
                    if not isinstance(renewed, dict) or renewed.get("id") != task_id:
                        lease_lost.set()
                        return
                except Exception:
                    # Do not allow a worker to assume it still owns a task after
                    # losing contact with its coordinator.
                    lease_lost.set()
                    return

        heartbeat = threading.Thread(
            target=keep_lease_alive,
            name=f"openswarm-lease-{self.worker_id}",
            daemon=True,
        )
        heartbeat.start()
        try:
            try:
                result = self.adapter(task["payload"])
            except Exception as exc:
                if not lease_lost.is_set():
                    self.client.finish(
                        task_id,
                        self.worker_id,
                        error=f"{type(exc).__name__}: {exc}"[:2000],
                    )
            else:
                if not lease_lost.is_set():
                    self.client.finish(task_id, self.worker_id, result=result)
        finally:
            stop_heartbeat.set()
            heartbeat.join(timeout=2)
        return True

    def run_forever(
        self,
        stop_event: threading.Event | None = None,
        *,
        max_tasks: int | None = None,
    ) -> int:
        """Process tasks until stopped; return the number of claimed tasks handled."""
        if max_tasks is not None and max_tasks < 0:
            raise ValueError("max_tasks must be non-negative")
        stop = stop_event or threading.Event()
        handled = 0
        while not stop.is_set() and (max_tasks is None or handled < max_tasks):
            if self.run_once():
                handled += 1
            else:
                stop.wait(self.poll_interval)
        return handled
