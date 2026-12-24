"""Run a harmless example worker against a local OPEN-SWARM node.

Start a node first:
    python -m openswarm serve --data-dir ./.openswarm

Then run:
    python examples/echo_worker.py --url http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import os

from openswarm.client import NodeClient
from openswarm.worker import Worker


def describe(payload: dict) -> dict:
    """Return a structured description; never execute task payloads as code."""
    return {
        "accepted": True,
        "received_keys": sorted(payload.keys()),
        "description": str(payload.get("description", "")),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the OPEN-SWARM example worker")
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--worker-id", default="example-worker")
    parser.add_argument("--token", default=os.environ.get("OPENSWARM_TOKEN"))
    parser.add_argument("--max-tasks", type=int, default=1)
    args = parser.parse_args()

    client = NodeClient(args.url, args.token)
    worker = Worker(client, args.worker_id, describe)
    print(json.dumps({"handled": worker.run_forever(max_tasks=args.max_tasks)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
