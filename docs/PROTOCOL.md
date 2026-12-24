# OPEN-SWARM HTTP Protocol v1

This document describes the initial coordination protocol. The API is intentionally small and versioned under `/v1`.

## Transport and authentication

- JSON request and response bodies use UTF-8.
- The public liveness endpoint is `GET /health`.
- When `OPENSWARM_TOKEN` is configured, administrative and worker-control `/v1/*` routes require `Authorization: Bearer <token>`. The two federation routes authenticate with Ed25519 peer signatures instead.
- Nodes may use independent bearer tokens for local administration and worker control. Signed federation does not require a shared token once both peers have pinned each other's public keys.
- Remote deployments should use HTTPS and network restrictions.

## Node identity and peer pinning

`GET /v1/node` returns the stable node UUID, Ed25519 public key (base64url), key type, and SHA-256 fingerprint. `POST /v1/peers` may include both `node_id` and `public_key`; the receiver validates the Ed25519 public-key encoding and stores its fingerprint. Supplying only one identity field is rejected. The CLI `peer-add --expected-fingerprint` compares the observed fingerprint with an independently obtained value before saving the peer. Without that option, the operation is trust-on-first-use.

`POST /v1/federation/tasks` is authenticated by an Ed25519 signature from a peer already pinned in the receiver's peer registry. The signed canonical message contains the uppercase HTTP method, exact request path, destination node ID (audience), Unix timestamp, random 128-bit nonce, and SHA-256 digest of the raw request body. The receiver enforces a five-minute timestamp window and stores nonces to reject replay. The signature is verified against the pinned public key; the sender cannot select an arbitrary source node because the server overwrites `payload.source_node` with the authenticated node ID. Every federation request must include a caller-stable `idempotency_key` (1–128 characters). The receiving node enforces uniqueness for `(origin_node, idempotency_key)`. A duplicate delivery returns the original task only when its payload, attempt limit, and origin task ID match; changed parameters using the same key are rejected. Clients must persist and reuse both the key and origin task ID when retrying after an uncertain network outcome. `POST /v1/federation/results` uses the same signature and replay-protection rules. Its body contains `origin_task_id`, `remote_task_id`, `idempotency_key` (`result:<origin_task_id>`), `status`, `result`, and `error`. The origin accepts a callback only when the origin record exists and the authenticated peer matches the expected remote node. The receiving node persists the callback in SQLite in the same transaction as task completion, retries with exponential backoff, and marks it `dead` after 20 unsuccessful attempts. Duplicate callbacks are idempotent. Other administrative and worker-control routes continue to use bearer-token authentication. Key rotation and revocation are not yet implemented.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Public liveness and protocol version |
| GET | `/v1/node` | Node ID, Ed25519 public key, fingerprint, and software/protocol version |
| GET | `/v1/tasks?limit=100` | List recent tasks (limit 1–500) |
| GET | `/v1/tasks/{task_id}` | Fetch one task |
| POST | `/v1/tasks` | Enqueue a local task using bearer authentication |
| POST | `/v1/federation/tasks` | Enqueue an idempotent task from a pinned peer using an Ed25519 request signature |
| POST | `/v1/federation/results` | Deliver a signed, idempotent result callback to the originating node |
| POST | `/v1/tasks/claim` | Atomically claim the oldest available task |
| POST | `/v1/tasks/{task_id}/finish` | Complete or fail a task |
| GET | `/v1/peers` | List operator-registered peers |
| POST | `/v1/peers` | Add or update a trusted peer |

## Task lifecycle

`queued → running → completed`

A task may instead transition from `running` to `failed`. A running task whose lease expires may be claimed by another worker. Claiming uses a SQLite write transaction so concurrent claim requests do not receive the same active task.

### Submit

```json
{"payload":{"description":"process this work item"}}
```

### Claim

```json
{"worker_id":"worker-01","lease_seconds":60}
```

Lease duration is 5–3600 seconds. The response is `{"task": null}` when no work is available.

### Finish successfully

```json
{"worker_id":"worker-01","result":{"ok":true}}
```

### Finish with an error

```json
{"worker_id":"worker-01","error":"worker could not process task"}
```

Only the worker ID recorded on the current running task may finish it. A stale or unauthorized completion receives HTTP 409.

## Error behavior

Responses use JSON objects with an `error` field. Common status codes:

- 400: malformed JSON or invalid input
- 401: missing or invalid bearer token
- 404: unknown route or task
- 409: task is not currently owned by the completing worker
- 413: request payload exceeds the size limit

The initial request body limit is 256 KiB.

## Trust model and non-goals

Peer registration is explicit and operator-controlled. An expected fingerprint check verifies the remote Ed25519 public key before pinning; without that check, enrollment is trust-on-first-use and should be verified out of band. Signed federation authenticates the pinned peer and intended destination, but does not encrypt traffic. There is no consensus, automatic discovery, or exactly-once execution. Do not treat remote task content as executable instructions.
