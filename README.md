# OPEN-SWARM by PepeClaus

**Development milestone 02 · An open-source foundation for independent agent nodes and peer-to-peer task coordination.**

OPEN-SWARM is a small, inspectable Python framework for running independent nodes, exchanging tasks over HTTP, and coordinating work without requiring a centralized SaaS platform or a paid AI provider.

> Status: initial MVP foundation. The first milestone is a reliable, testable node and task protocol—not a claim that a production-scale decentralized network already exists.

## What this project is

- A node you can run on your own machine or server.
- A local SQLite task queue with durable state.
- An HTTP API for health, node identity, tasks, and trusted peers.
- Explicit peer registration, Ed25519-signed federation, replay protection, and per-origin idempotent task delivery.
- A CLI for starting nodes and managing work.
- An open core with no paid service, hosted account, API key, or PepeClaus token requirement.

## What it is not (yet)

This milestone is not a consensus network, distributed database, autonomous agent brain, automatic peer discovery, distributed scheduling, encrypted transport layer, or production-hardened public internet service. Node keypairs and peer key pinning exist. Federated task submissions and result callbacks require Ed25519 signatures from pinned peers, bound to the destination node, with timestamp and nonce replay checks; ordinary node administration and worker-control routes remain protected by each node's bearer token. Nodes do not automatically trust or discover strangers. Use HTTPS or a private network when crossing untrusted networks. The peer registry is an operator-managed trust list. The receiver must pin the sender before accepting signed federation. Both sides must pin each other when result callbacks are required.

## Requirements

- Python 3.10+
- `cryptography` for Ed25519 node identity; installed by `pip install .`

## Quick start

From the repository root:

```bash
python -m pip install .
python -m openswarm init --data-dir ./.openswarm
python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
```

In another terminal:

```bash
python -m openswarm status --url http://127.0.0.1:8765
python -m openswarm submit "Summarize the project goals" --url http://127.0.0.1:8765
python -m openswarm tasks --url http://127.0.0.1:8765
```

Claim and finish work from a worker process:

```bash
python -m openswarm claim --worker-id worker-01 --url http://127.0.0.1:8765
python -m openswarm finish TASK_ID --worker-id worker-01 --result '{"ok":true}' --url http://127.0.0.1:8765
```

Replace `TASK_ID` with the ID returned by the claim command. Use `--error "reason"` instead of `--result` to mark a task failed.

The task API stores work; it does not execute an AI model. Execution is deliberately left to a worker or agent integration. This keeps the coordination layer independent of any particular model provider.

## Run a provider-neutral worker

OPEN-SWARM now includes a small worker loop that claims tasks, passes each task payload to an operator-supplied Python adapter, and reports the adapter result or failure to the node. The core does not dynamically load code from task payloads and does not require a model provider.

Start a node, then submit a task in another terminal:

```bash
python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
python -m openswarm submit "Describe this task" --url http://127.0.0.1:8765
```

Run the included harmless example adapter from the repository root:

```bash
python examples/echo_worker.py --url http://127.0.0.1:8765 --max-tasks 1
```

For custom integrations, inject a callable adapter:

```python
from openswarm.client import NodeClient
from openswarm.worker import Worker

def my_adapter(payload: dict) -> dict:
    # Call your own local model or approved service here.
    # Apply your own tool permissions, validation, and sandboxing.
    return {"received": payload}

worker = Worker(
    NodeClient("http://127.0.0.1:8765"),
    worker_id="my-worker",
    adapter=my_adapter,
)
worker.run_forever()
```

The adapter is trusted local code. Do not let untrusted task payloads select Python modules, shell commands, tools, or credentials. Run workers with least privilege and add explicit timeouts and sandboxing appropriate to your environment.

## Run a second node

Start another node on a different port:

```bash
python -m openswarm init --data-dir ./.openswarm-peer
python -m openswarm serve --data-dir ./.openswarm-peer --host 127.0.0.1 --port 8766
```

Retrieve both fingerprints and compare them through a separate trusted channel. Then pin each node on the other:

```bash
python -m openswarm status --url http://127.0.0.1:8765
python -m openswarm status --url http://127.0.0.1:8766
python -m openswarm peer-add http://127.0.0.1:8766 --url http://127.0.0.1:8765 --expected-fingerprint NODE_B_FINGERPRINT
python -m openswarm peer-add http://127.0.0.1:8765 --url http://127.0.0.1:8766 --expected-fingerprint NODE_A_FINGERPRINT
python -m openswarm peers --url http://127.0.0.1:8765
python -m openswarm origins --data-dir ./.openswarm
```

Forward a task to the trusted peer. Supply a stable idempotency key if you may need to retry the same submission:

```bash
python -m openswarm submit "Run the second-node demo" --to-peer http://127.0.0.1:8766 --url http://127.0.0.1:8765 --identity-dir ./.openswarm --idempotency-key demo-001
```

## Security

- The server binds to loopback by default in the CLI example.
- Set `OPENSWARM_TOKEN` to require bearer authentication for write operations and peer/task data access. Each node may use its own token. Signed federation submissions authenticate with pinned Ed25519 keys and do not require a shared bearer token.
- Keep peer URLs operator-managed. Do not register unknown peers.
- Do not expose an unauthenticated node to the public internet.
- Use a reverse proxy with HTTPS, firewall rules, and a strong token for remote deployments.
- Task payloads are data, not trusted instructions. Any worker executing tasks must apply its own sandboxing and authorization policy.

Example protected node:

```bash
OPENSWARM_TOKEN="replace-with-a-long-random-secret" python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
```

Pass the local node token with `--token`. During peer enrollment, pass the remote node's token with `--peer-token`. Once both public keys are pinned, signed task forwarding does not require a shared bearer token.

## Deployment

A minimal Docker deployment is included. Copy `.env.example` to `.env`, replace the token with a strong random secret, then run:

```bash
docker compose up --build -d
docker compose logs -f
```

The published port is bound to host loopback by default. For remote access, use a private network or a TLS reverse proxy and configure firewall restrictions. See [docs/OPERATIONS.md](docs/OPERATIONS.md) for multi-node setup, backups, and operational guidance.

## Architecture and replication model

Each node owns its own SQLite database and explicitly configured peer list. Operators can forward tasks to trusted peers and run workers independently. This is a federated task network, not consensus-based database replication: forwarded tasks are owned by the receiving node. Results are returned to the origin through a signed, durable callback outbox with exponential backoff and a 20-attempt dead-letter limit. This does not provide global scheduling or exactly-once execution. Design adapters to be idempotent because expired leases can lead to re-execution. A task defaults to three total claims; submitters may set `max_attempts` from 1 to 20. If a worker lease expires, another worker may reclaim the task until the attempt limit is reached. Once exhausted, the task is marked `failed` with an explicit lease-exhaustion error. A worker whose lease has expired cannot renew or finish the task, even if no replacement worker has claimed it yet. Explicit adapter-reported task failures remain terminal in this version; worker-task retry scheduling is separate from the result-callback outbox.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the trust model, guarantees, current limitations, and protocol roadmap.

## Development and tests

```bash
python -m unittest discover -s tests -v
```

No network access or external services are needed for the test suite.

## Current MVP scope

- [x] Stable node UUID and persistent Ed25519 keypair
- [x] Public-key fingerprint discovery and explicit peer-key pinning
- [x] Local node health endpoint
- [x] SQLite-backed task persistence
- [x] Task submission and listing
- [x] Atomic task claiming with leases
- [x] Lease renewal and stale-worker completion rejection
- [x] Bounded crash recovery (configurable 1–20 attempts; exhausted tasks fail)
- [x] Task completion and failure reporting
- [x] Explicit trusted-peer registry
- [x] Forwarding tasks to a registered peer
- [x] Optional bearer-token protection
- [x] Standard-library test suite and CI
- [x] Worker runtime and pluggable execution adapters
- [x] Ed25519-signed federated task submission with timestamp and nonce replay protection
- [x] Per-origin idempotency keys for duplicate-safe federated task acceptance
- [x] Origin-correlated result callbacks through a durable signed outbox
- [x] Exponential outbox retry, bounded dead-letter state, and local retry commands
- [x] Three-node nested federation integration test
- [x] Destination-bound peer signatures and strict idempotency parameter matching
- [ ] Signed authentication for all peer-management and task-control routes; key rotation and revocation
- [ ] Signed worker/agent identities and scoped capabilities
- [ ] Durable sender-side task submission outbox and global scheduling
- [ ] Protocol version negotiation and compatibility tests
- [ ] Encrypted peer transport and deployment hardening

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), review [SECURITY.md](SECURITY.md), and keep changes small, tested, and documented.

## Project links

- PepeClaus project hub: https://github.com/PepeClaus69/Pepe-Claus
- Community-built Telegram channel: https://t.me/OfficialPepeClause

The software is open source and does not require purchasing or holding any token to use, inspect, or contribute.

## License

MIT. See [LICENSE](LICENSE).
