"""Command line interface for OPEN-SWARM."""
from __future__ import annotations

import argparse
import json
import os
import sys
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

    peer = sub.add_parser("peer-add", help="register a trusted peer on this node")
    peer.add_argument("peer_url")
    peer.add_argument("--name")
    peer.add_argument("--url", default="http://127.0.0.1:8765")
    peer.add_argument("--token")

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            store = Store(Path(args.data_dir) / "openswarm.sqlite3")
            print(json.dumps({
                "initialized": True, "node_id": store.node_id(), "database": str(store.path)
            }, indent=2))
            return 0
        if args.command == "serve":
            if not 1 <= args.port <= 65535:
                parser.error("--port must be between 1 and 65535")
            serve(args.data_dir, args.host, args.port)
            return 0

        client = _client(args)
        if args.command == "status":
            print(json.dumps({"health": client.health(), "node": client.identity()}, indent=2))
        elif args.command == "tasks":
            print(json.dumps(client.tasks(), indent=2))
        elif args.command == "peers":
            print(json.dumps(client.peers(), indent=2))
        elif args.command == "submit":
            source_node = client.identity()["node_id"]
            target = client
            if args.to_peer:
                registered = {peer["url"].rstrip("/") for peer in client.peers()["peers"]}
                peer_url = args.to_peer.rstrip("/")
                if peer_url not in registered:
                    raise NodeError("target is not in this node's trusted peer list; register it with peer-add first")
                target = NodeClient(peer_url, args.token or os.environ.get("OPENSWARM_TOKEN"))
            task = target.submit({"description": args.description, "source_node": source_node})
            print(json.dumps(task, indent=2))
        elif args.command == "peer-add":
            print(json.dumps(client.add_peer(args.peer_url, args.name), indent=2))
        return 0
    except (NodeError, ValueError) as exc:
        print(f"OPEN-SWARM: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
