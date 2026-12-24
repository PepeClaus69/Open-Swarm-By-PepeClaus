# OPEN-SWARM architecture

## Design objective

OPEN-SWARM is a federated, operator-controlled task network. Each node owns its own SQLite database, node identifier, task lifecycle, worker processes, and explicitly configured peer list. Nodes communicate over HTTP; no central PepeClaus service is required.

## Current implementation

- **Node identity:** a stable UUID plus a persistent Ed25519 keypair stored in the node's SQLite metadata. The public key and SHA-256 fingerprint are exposed through the authenticated node endpoint. The SQLite database file is restricted to owner read/write permissions where the platform permits.
- **Persistence:** SQLite in WAL mode with per-operation connections and transactional task claiming.
- **Task lifecycle:** queued -> running -> completed or failed. A running task has a worker owner and lease expiry.
- **Concurrency:** task claims use `BEGIN IMMEDIATE` so competing workers cannot claim the same queued row concurrently.
- **Lease recovery:** an expired running task can be reclaimed up to a configurable attempt limit (default three, allowed range 1–20). Each successful claim increments the durable attempt counter. Exhausted tasks transition to `failed` with an explicit lease-exhaustion error.
- **Lease fencing:** renewals and completion both require the current worker to own a still-live lease. A worker cannot publish a late result after expiry, even if another worker has not claimed the task yet.
- **Schema migration:** older SQLite databases receive the attempt and availability columns in place when opened.
- **Worker execution:** a local, operator-supplied adapter receives a JSON payload. Payloads are never evaluated as Python or shell commands by the core.
- **Peer identity pinning:** peer registration can store the remote node UUID, Ed25519 public key, and SHA-256 fingerprint. The CLI supports an expected fingerprint check; without it, registration is trust-on-first-use and must be verified out of band.
- **Signed federation:** `/v1/federation/tasks` accepts requests only from explicitly pinned Ed25519 peers. Signatures bind method, path, destination node ID (audience), timestamp, nonce, and raw-body digest. Five-minute timestamp tolerance and durable per-peer nonce storage prevent stale/replayed requests.
- **Idempotent acceptance:** each federated task carries a caller-stable idempotency key unique per origin node. A retry returns the original task only when the payload, attempt limit, and origin correlation ID match; reusing a key with changed parameters is rejected.
- **Origin-correlated results:** the origin persists an origin-task record before forwarding. The receiving node creates a durable result callback outbox entry in the same transaction that completes the remote task. The callback is signed and correlated to the origin task ID and authenticated remote node.
- **Result outbox recovery:** callbacks retry with exponential backoff (2 seconds up to 300 seconds), then move to a `dead` state after 20 failed attempts. Operators can inspect `outbox` and manually requeue with `outbox-retry`.
- **Federation:** operators explicitly register peer URLs. A coordinator can submit work to a registered peer using the CLI's peer-target option.
- **Transport access control:** optional bearer-token authentication. Non-loopback server binds are refused unless `OPENSWARM_TOKEN` is set.

## Trust and security boundaries

The Ed25519 keypair establishes a persistent cryptographic identity and the peer registry pins public keys. The federated task submission endpoint verifies Ed25519 signatures from pinned peers and rejects stale timestamps and replayed nonces. Other administrative and worker-control API routes still use the configured bearer token; that token is access control, not proof of node identity. Nodes configured with the same token share access within that domain. Peer registration is an operator decision. The HTTP API is not encrypted by itself: use loopback, a private overlay network, or a reverse proxy providing TLS. Do not expose a node directly to the public internet.

A worker adapter is trusted local code. Treat task payloads as untrusted data. Adapters must validate input, restrict tools, avoid shell interpolation, enforce timeouts, and run with least privilege. The example adapter is intentionally harmless.

## Replication semantics and limitations

This release is federated task forwarding, not consensus replication. Each node has its own authoritative task database. Forwarding a task to a peer creates work on that peer; it does not create a globally replicated database or guarantee exactly-once execution. Worker leases provide bounded at-least-once recovery behavior: a task may be executed again after a lease expires or a worker loses connectivity, up to its configured maximum number of claims. Once that limit is reached the task is marked failed. Explicit adapter-reported task failures are terminal in this version. The result-callback outbox has its own retry and dead-letter lifecycle. Adapters should therefore be idempotent.

There is no automatic peer discovery, global scheduler, consensus algorithm, distributed transaction, signed authentication on every API route, key rotation/revocation, or durable sender-side task-submission outbox yet. Three-node nested delegation is covered by an integration test, but routing and delegation remain application-orchestrated rather than automatically scheduled. Result callbacks are durable and retryable, but task submission itself is currently initiated synchronously by the CLI/client. Those features require explicit protocol design and failure testing before being represented as production capabilities.

## Operational deployment

Run one node per independently operated machine or container. Persist each node's data directory. Give each operator a unique node identity and configure trusted peers deliberately. For remote communication, put nodes on a private network or use HTTPS at a reverse proxy. Back up SQLite data with a consistent SQLite backup procedure rather than copying a live database file blindly.

## Next protocol milestones

1. Signed authentication for peer-management and all inter-node control routes; key rotation and revocation.
2. Durable sender-side task-submission outbox and operator-visible delivery recovery.
3. Version negotiation and capability advertisement.
4. Network partition, restart, duplicate-delivery, and clock-skew fault-injection tests.
5. Key rotation/revocation and signed worker identity.
6. Deployment hardening and independent security review.
