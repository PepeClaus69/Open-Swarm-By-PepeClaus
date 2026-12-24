# OPEN-SWARM architecture

## Design objective

OPEN-SWARM is a federated, operator-controlled task network. Each node owns its own SQLite database, node identifier, task lifecycle, worker processes, and explicitly configured peer list. Nodes communicate over HTTP; no central PepeClaus service is required.

## Current implementation

- **Node identity:** a UUID persisted in each node's SQLite metadata table.
- **Persistence:** SQLite in WAL mode with per-operation connections and transactional task claiming.
- **Task lifecycle:** queued -> running -> completed or failed. A running task has a worker owner and lease expiry.
- **Concurrency:** task claims use `BEGIN IMMEDIATE` so competing workers cannot claim the same queued row concurrently.
- **Lease recovery:** an expired running task can be reclaimed up to a configurable attempt limit (default three, allowed range 1–20). Each successful claim increments the durable attempt counter. Exhausted tasks transition to `failed` with an explicit lease-exhaustion error.
- **Lease fencing:** renewals and completion both require the current worker to own a still-live lease. A worker cannot publish a late result after expiry, even if another worker has not claimed the task yet.
- **Schema migration:** older SQLite databases receive the attempt and availability columns in place when opened.
- **Worker execution:** a local, operator-supplied adapter receives a JSON payload. Payloads are never evaluated as Python or shell commands by the core.
- **Federation:** operators explicitly register peer URLs. A coordinator can submit work to a registered peer using the CLI's peer-target option.
- **Transport access control:** optional bearer-token authentication. Non-loopback server binds are refused unless `OPENSWARM_TOKEN` is set.

## Trust and security boundaries

The current bearer token is a shared-secret trust domain, not cryptographic node identity. Nodes configured with the same token share access within that domain. Peer registration is an operator decision. The HTTP API is not encrypted by itself: use loopback, a private overlay network, or a reverse proxy providing TLS. Do not expose a node directly to the public internet.

A worker adapter is trusted local code. Treat task payloads as untrusted data. Adapters must validate input, restrict tools, avoid shell interpolation, enforce timeouts, and run with least privilege. The example adapter is intentionally harmless.

## Replication semantics and limitations

This release is federated task forwarding, not consensus replication. Each node has its own authoritative task database. Forwarding a task to a peer creates work on that peer; it does not create a globally replicated database or guarantee exactly-once execution. Worker leases provide bounded at-least-once recovery behavior: a task may be executed again after a lease expires or a worker loses connectivity, up to its configured maximum number of claims. Once that limit is reached the task is marked failed. Explicit adapter-reported failures are terminal in this version; delayed exponential retries and a separate dead-letter queue are not yet implemented. Adapters should therefore be idempotent.

There is no automatic peer discovery, global scheduler, consensus algorithm, distributed transaction, signed message identity, or automatic result replication to an origin node yet. Those features require explicit protocol design and failure testing before being represented as production capabilities.

## Operational deployment

Run one node per independently operated machine or container. Persist each node's data directory. Give each operator a unique node identity and configure trusted peers deliberately. For remote communication, put nodes on a private network or use HTTPS at a reverse proxy. Back up SQLite data with a consistent SQLite backup procedure rather than copying a live database file blindly.

## Next protocol milestones

1. Per-node public-key identities and signed peer messages.
2. Durable outbound delivery records, acknowledgements, and idempotency keys.
3. Origin-correlated result return and retry/dead-letter policy.
4. Version negotiation and capability advertisement.
5. Multi-node integration tests with network partitions, restarts, duplicate delivery, and clock skew.
6. Deployment hardening and independent security review.
