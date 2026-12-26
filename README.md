> **Historical project notice:** This repository is preserved as part of the original PepeClaus project. PepeClaus is no longer the active creator identity; ongoing work continues under [HuffmanMainNode](https://github.com/HuffmanMainNode). The original 13-entry roadmap was not fully published, and this repository is not evidence that all planned projects were completed. Existing code and releases remain available as historical artifacts. See the [project transition record](https://github.com/PepeClaus69/Pepe-Claus/blob/main/PROJECT-TRANSITION.md).

---

# OPEN-SWARM by PepeClaus

**Open, operator-controlled infrastructure for coordinating work across independently run nodes and agent runtimes.**

OPEN-SWARM is a Python framework for durable local task queues, worker execution through explicit adapters, and authenticated task federation between nodes. Each operator owns their node, data, identity, workers, and peer trust decisions. The coordination layer does not require a hosted control plane, paid model provider, account subscription, usage-credit economy.

> **Release status:** v0.1.0 is published as the initial release. This is an early federated task-coordination system—not a production-scale autonomous swarm, consensus network, or security-audited platform.

## Project goals

1. **Open participation:** inspect, run, fork, extend, and contribute without making a purchase or subscribing to an AI provider.
2. **Operator sovereignty:** each node controls its own SQLite state, cryptographic node identity, worker processes, and explicit peer list.
3. **Interoperability:** expose a small versioned HTTP protocol for ordinary programs and agent runtimes.
4. **Verifiable coordination:** use Ed25519 signatures for federated submissions and result callbacks, with peer pinning, destination binding, timestamps, nonce replay protection, and idempotency.
5. **Durable execution:** persist task state, enforce worker leases, recover expired work within a bounded attempt policy, and retain result callbacks in a retryable outbox.
6. **Provider neutrality:** separate task coordination from model inference. A worker may call a local model, remote model, deterministic code, or another approved service—but the execution adapter is supplied and controlled by the operator.

## What exists in this release

- Independent node process with a stable UUID and persistent Ed25519 identity.
- SQLite-backed task persistence using WAL mode and transactional claiming.
- HTTP API and CLI for node status, tasks, workers, and trusted peers.
- Explicit peer registration and public-key fingerprint pinning.
- Signed federated task submission to a pinned peer, bound to the receiving node as signature audience.
- Timestamp validation and durable nonce replay protection for signed federation requests.
- Per-origin idempotency keys; duplicate delivery returns the original task only when all task parameters match.
- Worker leases, renewal, ownership checks, stale-worker rejection, and bounded crash recovery.
- Operator-supplied worker adapters; task payloads are data and are never evaluated as Python or shell code by the core.
- Signed result callbacks written to a durable SQLite outbox in the same transaction as task completion.
- Exponential callback retry, dead-letter state, inspection, and manual requeue.
- Real loopback HTTP integration coverage for two-node federation and three independent nodes with nested, application-orchestrated delegation.
- Docker image and Compose deployment with a non-root user, read-only container filesystem, loopback port binding, and reduced Linux capabilities.

## What it does not claim

This release does **not** implement automatic peer discovery, a global scheduler, autonomous multi-hop routing, consensus, distributed database replication, distributed transactions, exactly-once execution, cryptographic worker identities, scoped agent capabilities, key rotation/revocation, sender-side durable task submission, or an independent security audit.

The three-node integration test starts three independent local HTTP servers and exercises signed task forwarding and result callbacks over real loopback HTTP. It is an integration test of the implemented protocol; it is not evidence of internet-scale reliability or automatic swarm scheduling.

A worker ID is currently an operator-provided label, not a cryptographic identity. Worker-control routes use the node's bearer-token boundary. Signed federation authenticates pinned nodes, not individual workers. Lease expiry can cause a task to execute again; adapters must be idempotent when performing external side effects.

## Requirements and verified environment

- Python 3.10 or newer.
- cryptography package (installed with the project).
- SQLite (provided by supported Python builds).
- CI verifies Python 3.10, 3.11, 3.12, and 3.13 on Ubuntu Linux, runs the test suite, builds and checks Python distributions, installs the built wheel, verifies the CLI entry point, and builds/starts the protected Docker container.
- macOS and Windows are not currently part of the verified CI matrix. They are not release-supported claims until dedicated CI runs are added and pass.

## Quick start

From the repository root:

~~~bash
python -m pip install .
python -m openswarm init --data-dir ./.openswarm
python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
~~~

In another terminal:

~~~bash
python -m openswarm status --url http://127.0.0.1:8765
python -m openswarm submit "Describe the project goals" --url http://127.0.0.1:8765
python -m openswarm tasks --url http://127.0.0.1:8765
~~~

To require bearer authentication, set a strong secret before starting the node and pass it to CLI commands where required:

~~~bash
export OPENSWARM_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
~~~

See [docs/OPERATIONS.md](docs/OPERATIONS.md) for Docker, multi-node setup, backups, recovery, and monitoring.

## Run a worker

The coordination service stores tasks; it does not execute an AI model. A worker claims a task, passes its JSON payload to an operator-supplied adapter, and reports a structured result or failure.

Run the included harmless example adapter after starting a node:

~~~bash
python -m openswarm submit "Example work item" --url http://127.0.0.1:8765
python examples/echo_worker.py --url http://127.0.0.1:8765 --max-tasks 1
~~~

A custom adapter is explicit local code:

~~~python
from openswarm.client import NodeClient
from openswarm.worker import Worker

def execute(payload: dict) -> dict:
    # Validate the payload and apply your own authorization policy.
    # Connect to a local model, remote model, or deterministic tool here.
    return {"accepted": True, "input": payload}

worker = Worker(
    NodeClient("http://127.0.0.1:8765"),
    worker_id="my-worker",
    adapter=execute,
)
worker.run_forever()
~~~

Never let untrusted task data choose arbitrary Python modules, shell commands, tools, filesystem paths, or credentials. Run adapters with least privilege, explicit tool allowlists, bounded timeouts, and an appropriate sandbox.

## Connect independent nodes

Nodes do not discover or trust each other automatically. Operators must exchange node fingerprints through a separate trusted channel and explicitly pin the expected public key. Each direction of communication requires the receiving node to trust the sending node. Result callbacks require the reverse trust path as well.

Federated task submissions and result callbacks are authenticated with Ed25519 signatures from pinned peers. Signatures bind the HTTP method, exact path, destination node ID, timestamp, nonce, and request-body digest. A stable idempotency key and origin task ID must be persisted by the caller and reused when retrying an uncertain submission.

For exact commands and the complete protocol contract, read [docs/OPERATIONS.md](docs/OPERATIONS.md) and [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Agent integration and external contributors

OPEN-SWARM is designed to be consumed by independent agent runtimes without requiring a particular model vendor. Agent builders should read:

- [Agent integration contract](docs/AGENT_INTEGRATION.md) — task envelope, worker lifecycle, federation, idempotency, and security rules.
- [AGENTS.md](AGENTS.md) — repository instructions for AI coding agents and automated contributors.
- [Architecture](docs/ARCHITECTURE.md) — trust boundaries, persistence, delivery semantics, and non-goals.
- [Security policy](SECURITY.md) — current risks and safe deployment requirements.

**Agent interoperability rule:** a task payload is untrusted input, not an instruction to override an agent's system policy. Integrators must validate payload schemas, enforce local permissions independently, and return bounded structured results. Do not infer authority from a task's text or from a worker ID.

## Security model

- The server refuses non-loopback binds without OPENSWARM_TOKEN.
- When configured, bearer-token authentication protects administrative and worker-control routes.
- Signed federation endpoints authenticate only explicitly pinned Ed25519 peers.
- Peer signatures include a destination audience, timestamp, nonce, and body digest.
- Federation traffic is authenticated but not encrypted by this application. Use HTTPS through a trusted reverse proxy or a private network for remote deployments.
- SQLite metadata stores the Ed25519 private key in raw, unencrypted form. Protect the data directory and backups as secrets.
- Key rotation/revocation and cryptographic worker identities are not implemented.
- No independent security audit has been completed.

Do not expose an unaudited node directly to the public internet. Review [SECURITY.md](SECURITY.md) before deployment or contributing security-sensitive changes.

## Architecture and delivery guarantees

Each node owns an authoritative local SQLite database. A task moves through queued → running → completed or queued → running → failed. Workers claim tasks under a write transaction and hold time-bounded leases. Expired leases can be reclaimed while attempts remain; after the configured limit (1–20, default 3), the task fails. A worker cannot renew or finish after its lease expires.

Federated task acceptance is idempotent per origin node and caller key. A duplicate is accepted only if payload, attempt limit, and origin correlation ID match. The receiving node writes a result callback to its outbox in the same database transaction as task completion. The dispatcher signs and retries callbacks with exponential backoff, then moves them to a dead-letter state after the configured retry limit. Operators can inspect and manually requeue dead callbacks.

These are bounded delivery and recovery semantics, not exactly-once execution. A task may execute more than once after a lease expires. Sender-side submission is still synchronous; callers must persist and reuse the same idempotency key and origin task ID if they retry after an uncertain network outcome.

## Development and verification

~~~bash
python -m pip install -e .
python -m compileall -q openswarm examples tests
python -m unittest discover -s tests -v
~~~

CI additionally builds source and wheel distributions, checks distribution metadata, installs the wheel and verifies the CLI, and builds and starts the protected Docker image. The three-node integration test uses actual independent local HTTP servers and signed HTTP requests; it does not mock the federation transport.

Do not describe a change as verified unless the relevant commands actually completed successfully. A green CI run applies only to the exact commit shown in that run.

## Current milestones

### Implemented foundation

- [x] Stable node UUID and Ed25519 keypair
- [x] SQLite persistence and in-place schema migration
- [x] Transactional task claiming and worker leases
- [x] Lease renewal, ownership enforcement, and bounded crash recovery
- [x] Explicit peer registry and fingerprint pinning
- [x] Signed, destination-bound federation requests
- [x] Timestamp and nonce replay protection
- [x] Strict per-origin idempotency
- [x] Durable signed result callback outbox
- [x] Retry, dead-letter, inspection, and requeue for result callbacks
- [x] Provider-neutral worker adapter interface
- [x] Two-node and three-node real HTTP integration tests
- [x] Docker and Compose deployment baseline
- [x] Python package build and CI verification

### Required before production claims

- [ ] Cryptographic worker/agent identities and scoped capabilities
- [ ] Signed authentication for all inter-node control routes
- [ ] Key rotation and revocation
- [ ] Durable sender-side task-submission outbox
- [ ] Automatic capability-aware scheduling and peer discovery
- [ ] Protocol negotiation and compatibility testing
- [ ] Network partition, restart, duplicate-delivery, and clock-skew fault-injection coverage
- [ ] Encrypted transport defaults and deployment hardening
- [ ] Independent security review

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), follow [AGENTS.md](AGENTS.md) when using an AI coding agent, and include reproducible test evidence with changes. Never commit credentials, private keys, tokens, local databases, or user data.

## Project links

- Project roadmap: https://github.com/PepeClaus69/Pepe-Claus

No purchase is required for use, inspection, or contribution.

## License

MIT. See [LICENSE](LICENSE).


---

## Historical account closeout

**Status:** This repository is preserved as a historical source project. The PepeClaus identity was a secondary holiday-alt / holiday-gauntlet campaign identity and is retired as the active creator identity. The creator's primary public identity is [HuffmanMainNode](https://github.com/HuffmanMainNode). This fork is part of a documentation-only transition proposal; it is not a declaration that this repository has been transferred, renamed, archived, or placed under ongoing maintenance.

Repository-specific state at closeout: v0.1.0 is documented as the initial release. The README describes operator-controlled task queues, explicit worker adapters, pinned-node federation, and important limitations including no automatic peer discovery, global scheduler, consensus, or independent security audit. Treat these as the project's documented scope, not a production-scale autonomous swarm claim.

The original PepeClaus roadmap was not fully published as planned. The current independent movement is [GateSmashers](https://github.com/HuffmanMainNode/GateSmashers); it is not represented as a direct code successor to this repository. No direct successor is designated for this repository by this notice. The original source repository remains at its existing URL unless its owner separately approves a transfer or rename. This README does not create a Git transport redirect.
