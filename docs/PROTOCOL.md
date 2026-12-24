# OPEN-SWARM HTTP Protocol v1

This document describes the initial coordination protocol. The API is intentionally small and versioned under `/v1`.

## Transport and authentication

- JSON request and response bodies use UTF-8.
- The public liveness endpoint is `GET /health`.
- When `OPENSWARM_TOKEN` is configured, all `/v1/*` routes require `Authorization: Bearer <token>`.
- The initial MVP uses one shared bearer token for nodes in the same trusted deployment. Per-peer credentials and signed requests are future work.
- Remote deployments should use HTTPS and network restrictions.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Public liveness and protocol version |
| GET | `/v1/node` | Node ID and software/protocol version |
| GET | `/v1/tasks?limit=100` | List recent tasks (limit 1–500) |
| GET | `/v1/tasks/{task_id}` | Fetch one task |
| POST | `/v1/tasks` | Enqueue a task |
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

Peer registration is explicit and operator-controlled. Registering a URL does not prove the remote node's identity; the current MVP has no cryptographic node identity, message signatures, consensus, or encrypted transport built into the protocol. Do not treat remote task content as executable instructions. These are planned hardening areas, not implemented guarantees.
