"""Durable signed delivery of completed remote-task results."""
from __future__ import annotations

import logging
import threading

from .client import NodeClient
from .store import Store

_LOG = logging.getLogger(__name__)


class OutboxDispatcher:
    """Retry result callbacks from the durable SQLite outbox."""

    def __init__(self, store: Store, poll_interval: float = 1.0) -> None:
        if poll_interval < 0.05:
            raise ValueError("poll_interval must be at least 0.05 seconds")
        self.store = store
        self.poll_interval = poll_interval

    def dispatch_once(self, limit: int = 100) -> int:
        delivered = 0
        identity = None
        for item in self.store.list_due_outbox(limit):
            try:
                if identity is None:
                    identity = (
                        self.store.node_id(),
                        self.store.private_key_bytes(),
                    )
                client = NodeClient(
                    item["peer_url"], node_id=identity[0], signing_key=identity[1],\n                    audience_node_id=item["destination_node"]
                )
                client.submit_result(item["payload"])
            except Exception as exc:
                try:
                    self.store.mark_outbox_retry(
                        item["id"], f"{type(exc).__name__}: {exc}"
                    )
                except Exception:
                    _LOG.exception("could not reschedule outbox event %s", item["id"])
            else:
                self.store.mark_outbox_delivered(item["id"])
                delivered += 1
        return delivered

    def run_forever(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                self.dispatch_once()
            except Exception:
                _LOG.exception("federation outbox dispatch cycle failed")
            stop_event.wait(self.poll_interval)
