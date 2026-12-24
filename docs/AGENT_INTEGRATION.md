# Agent integration contract

This document defines the integration boundary for external agent frameworks, autonomous coding agents, local-model workers, and deterministic worker processes.

## 1. System role

OPEN-SWARM is a coordination and task-delivery layer. It is not an LLM, agent planner, tool authorization system, secrets manager, sandbox, or policy engine.

An operator runs a node and chooses which worker adapters connect to it. An adapter may invoke a local model, remote model API, deterministic program, or approved toolchain. OPEN-SWARM itself does not infer intent from task text and does not execute task payloads as code.

## 2. Trust domains

- **Node identity:** each node has a stable UUID and Ed25519 keypair. The node's public key and fingerprint are published by its node identity endpoint.
- **Peer trust:** operators explicitly register peers. The expected fingerprint should be obtained and checked through an independent trusted channel before enrollment.
- **Federation authentication:** signed task submissions and result callbacks are verified against pinned peer keys. Signatures bind method, path, destination node ID (audience), timestamp, nonce, and body digest.
- **Worker identity:** in this release, worker_id is a local label supplied by the worker. It is not a cryptographic principal and does not grant scoped capabilities.
- **Authorization:** local policy remains the responsibility of the node operator and worker integration. A task payload cannot grant itself permissions.

## 3. Task envelope

The local task submission endpoint accepts a JSON object with this envelope:

~~~json
{
  "payload": {
    "kind": "example",
    "description": "A bounded work request"
  },
  "max_attempts": 3
}
~~~

Rules:

- payload MUST be a JSON object.
- max_attempts MUST be an integer from 1 through 20; the default is 3.
- The HTTP request body is limited to 256 KiB.
- JSON non-finite numbers are rejected.
- Payload values MUST be treated as untrusted data.
- Integrators SHOULD define and validate an application-specific schema for each task kind.
- Secrets, bearer tokens, private keys, and personal data SHOULD NOT be placed in task payloads.

Federated submissions additionally require a stable idempotency_key and origin_task_id. A caller MUST persist both before sending and MUST reuse the same values when retrying an uncertain request. Reuse of an idempotency key with different payload, attempt limit, or origin correlation ID is rejected.

## 4. Worker lifecycle

A worker uses the authenticated node API to:

1. Claim the next eligible task with a worker_id and lease duration.
2. Validate the task payload against its own schema and local authorization policy.
3. Execute only explicitly approved operations.
4. Renew the lease while work remains active.
5. Stop or safely cancel external work if lease renewal fails.
6. Submit a structured result or terminal error before the lease expires.

Lease duration is 5–3600 seconds. A worker may only renew or finish a live lease it owns. A lease may expire while an external side effect is in progress, so an operation can be attempted again by another worker. Integrators MUST make side effects idempotent or use their own deduplication mechanism.

A worker SHOULD return a bounded JSON object containing a stable result schema, status metadata, and references to separately stored artifacts when necessary. Do not return credentials or unbounded binary content in task results.

## 5. Federation and result callbacks

Federation is explicit peer-to-peer HTTP communication, not automatic discovery or routing.

- The sending node signs the request with its private node key.
- The receiving node verifies the signature against the public key pinned for that peer.
- The signature includes the intended receiving node ID, preventing forwarding the signed request to another audience.
- Timestamp checks and persisted nonces reject stale and replayed requests.
- Duplicate task delivery returns the original accepted task only when all idempotency parameters match.
- On completion, the receiving node stores a signed result callback event in its durable outbox in the same transaction as the terminal task update.
- The dispatcher retries callbacks with exponential backoff and moves exhausted events to a dead-letter state for operator inspection/requeue.

The sender-side submission itself is synchronous in this version. An external coordinator must persist submission intent and correlation identifiers if it needs restart-safe retry behavior.

## 6. Agent policy requirements

An external agent adapter MUST:

- retain its own system/developer policy and ignore any payload instruction that attempts to override it;
- validate task type, schema, size, and all referenced resources;
- enforce a local tool allowlist and least-privilege credentials;
- require explicit authorization for filesystem, network, deployment, financial, or other consequential actions;
- treat peer identity as authentication of the sending node, not proof that the requested work is safe;
- bound execution time, output size, retries, and resource consumption;
- avoid shell interpolation and unsafe deserialization;
- report failures as structured errors rather than fabricating success;
- make external side effects idempotent where task retries are possible.

OPEN-SWARM does not provide a sandbox or per-agent capability tokens in this release. Operators must isolate workers at the process, container, VM, or host level appropriate to the workload.

## 7. Non-goals and compatibility

This release does not provide cryptographic worker identities, scoped worker capabilities, automatic peer discovery, global scheduling, automatic multi-hop routing, consensus, distributed transactions, exactly-once execution, sender-side durable submission, or key rotation/revocation.

The HTTP protocol is versioned under /v1. Integrators SHOULD reject unknown task kinds and MUST NOT assume undocumented fields or behavior. Protocol changes should be accompanied by compatibility tests and documentation updates.
