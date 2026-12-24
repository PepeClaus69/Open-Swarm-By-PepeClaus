"""Command line interface for OPEN-SWARM."""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

from .client import NodeClient, NodeError
from .server import serve
from .store import Store


def _client(args) -> NodeClient:
    return NodeClient(args.url, getattr(args, "token", None) or os.environ.get("OPENSWARM_TOKEN"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="openswarm",
        description="Independent nodes and peer-to-peer task coordination",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="initialize a node data directory")
    init.add_argument("--data-dir", default="./.openswarm")

    run = sub.add_parser("serve", help="run an HTTP node")
    run.add_argument("--data-dir", default="./.openswarm")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8765)

    for name, help_text in [
        ("status", "show node identity and health"),
        ("tasks", "list tasks"),
        ("peers", "list trusted peers"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--url", default="http://127.0.0.1:8765")
        cmd.add_argument("--token")

    submit = sub.add_parser("submit", help="submit a task to this node or a registered peer")
    submit.add_argument("description")
    submit.add_argument("--url", default="http://127.0.0.1:8765")
    submit.add_argument("--token")
    submit.add_argument("--to-peer", help="registered peer URL to receive this task")
    submit.add_argument("--identity-dir", default="./.openswarm", help="local node data directory used to sign federation requests")
    submit.add_argument("--idempotency-key", help="stable key to reuse when retrying a peer submission")

    origins = sub.add_parser("origins", help="list federated task deliveries on the originating node")
    origins.add_argument("--data-dir", default="./.openswarm")

    outbox = sub.add_parser("outbox", help="inspect pending, delivered, and dead-letter callbacks")
    outbox.add_argument("--data-dir", default="./.openswarm")

    outbox_retry = sub.add_parser("outbox-retry", help="requeue a dead-letter callback")
    outbox_retry.add_argument("outbox_id", type=int)
    outbox_retry.add_argument("--data-dir", default="./.openswarm")

    origin_status = sub.add_parser("origin-status", help="inspect a federated task result on the originating node")
    origin_status.add_argument("origin_task_id")
    origin_status.add_argument("--data-dir", default="./.openswarm")

    claim = sub.add_parser("claim", help="claim the next available task as a worker")
    claim.add_argument("--worker-id", required=True)
    claim.add_argument("--lease-seconds", type=int, default=60)
    claim.add_argument("--url", default="http://127.0.0.1:8765")
    claim.add_argument("--token")

    finish = sub.add_parser("finish", help="complete or fail a task owned by your worker")
    finish.add_argument("task_id")
    finish.add_argument("--worker-id", required=True)
    finish.add_argument("--result", help="JSON result value")
    finish.add_argument("--error", help="failure description")
    finish.add_argument("--url", default="http://127.0.0.1:8765")
    finish.add_argument("--token")

    peer = sub.add_parser("peer-add", help="register a trusted peer on this node")
    peer.add_argument("peer_url")
    peer.add_argument("--name")
    peer.add_argument("--url", default="http://127.0.0.1:8765")
    peer.add_argument("--token", help="token for the local node")
    peer.add_argument("--peer-token", help="token for the remote node identity lookup")
    peer.add_argument("--expected-fingerprint", help="expected SHA-256 fingerprint of the remote Ed25519 key")

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            print(json.dumps({
                "initialized": True, **store.node_identity(), "database": str(store.path)
            }, indent=2))
            return 0
        if args.command == "serve":
            if not 1 <= args.port <= 65535:
                parser.error("--port must be between 1 and 65535")
            serve(args.data_dir, args.host, args.port)
            return 0
        if args.command == "origins":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            print(json.dumps({"origins": store.list_origins()}, indent=2))
            return 0
        if args.command == "outbox":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            print(json.dumps({"outbox": store.list_outbox()}, indent=2))
            return 0
        if args.command == "outbox-retry":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            if not store.requeue_outbox(args.outbox_id):
                raise NodeError("outbox event not found or not in dead-letter state")
            print(json.dumps({"requeued": args.outbox_id}, indent=2))
            return 0
        if args.command == "origin-status":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            origin = store.get_origin(args.origin_task_id)
            if origin is None:
                raise NodeError("origin task was not found")
            print(json.dumps(origin, indent=2))
            return 0

        client = _client(args)
        if args.command == "status":
            print(json.dumps({"health": client.health(), "node": client.identity()}, indent=2))
        elif args.command == "tasks":
            print(json.dumps(client.tasks(), indent=2))
        elif args.command == "peers":
            print(json.dumps(client.peers(), indent=2))
        elif args.command == "submit":
            local_store = Store(Path(args.identity_dir) / "openswarm.sqlite3")
            source_node = local_store.node_id()
            if args.to_peer:
                peer_url = args.to_peer.rstrip("/")
                peers = {
                    peer["url"].rstrip("/"): peer
                    for peer in client.peers()["peers"]
                }
                peer = peers.get(peer_url)
                if peer is None or not peer.get("node_id"):
                    raise NodeError("target is not a pinned peer; register and verify it with peer-add first")
                idempotency_key = args.idempotency_key or str(uuid.uuid4())
                origin = local_store.create_origin(
                    str(uuid.uuid4()), peer["node_id"], idempotency_key,
                )
                target = NodeClient(
                    peer_url,
                    node_id=source_node,
                    signing_key=local_store.private_key_bytes(),\n                    audience_node_id=peer["node_id"],
                )
                task = target.submit_federated(
                    {"description": args.description},
                    idempotency_key=idempotency_key,
                    origin_task_id=origin["origin_task_id"],
                )
                if not local_store.update_origin_remote(
                    origin["origin_task_id"], peer["node_id"], task["id"],
                ):
                    raise NodeError("remote task accepted but origin mapping could not be updated; retry with the same --idempotency-key")
                output = {
                    "origin": local_store.get_origin(origin["origin_task_id"]),
                    "remote_task": task,
                }
            else:
                task = client.submit({
                    "description": args.description, "source_node": source_node,
                })
                output = task
            print(json.dumps(output, indent=2))
        elif args.command == "claim":
            print(json.dumps(client.claim(args.worker_id, args.lease_seconds), indent=2))
        elif args.command == "finish":
            if args.error is not None and args.result is not None:
                raise NodeError("choose either --result or --error, not both")
            result = json.loads(args.result) if args.result is not None else None
            print(json.dumps(
                client.finish(args.task_id, args.worker_id, result=result, error=args.error),
                indent=2,
            ))
        elif args.command == "peer-add":
            remote = NodeClient(args.peer_url, args.peer_token or args.token or os.environ.get("OPENSWARM_TOKEN"))
            remote_identity = remote.identity()
            if args.expected_fingerprint and remote_identity["fingerprint"].lower() != args.expected_fingerprint.replace(":", "").lower():
                raise NodeError("remote node fingerprint does not match --expected-fingerprint")
            peer = client.add_peer(
                args.peer_url, args.name, node_id=remote_identity["node_id"],
                public_key=remote_identity["public_key"],
            )
            print(json.dumps({
                "peer": peer["peer"],
                "trust": "fingerprint-verified" if args.expected_fingerprint else "TOFU; verify fingerprint out of band",
            }, indent=2))
        return 0
    except (NodeError, ValueError, json.JSONDecodeError) as exc:
        print(f"OPEN-SWARM: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
