# Changelog

All notable changes to OPEN-SWARM are documented here.

## 0.1.0 — first public release candidate

Release publication is gated on a successful CI run for the exact release commit.

### Included

- Independent SQLite-backed nodes with stable UUID and Ed25519 node identity.
- Authenticated, explicitly pinned peer federation for task submission and result callbacks.
- Destination-bound signatures, timestamp checks, nonce replay protection, and strict idempotency.
- Durable task lifecycle, worker leases, bounded crash recovery, and stale-worker fencing.
- Transactional result callback outbox with retry and dead-letter handling.
- Provider-neutral worker adapter interface.
- CLI, HTTP protocol documentation, Docker image, and Compose deployment baseline.
- Python 3.10–3.13 Ubuntu CI matrix, real local HTTP integration tests, package build checks, and protected-container smoke test.

### Known limitations

- No automatic peer discovery, global scheduler, or autonomous multi-hop routing.
- No consensus, distributed database replication, or exactly-once execution.
- No cryptographic worker identities or scoped worker capabilities.
- No key rotation/revocation.
- No durable sender-side task-submission outbox.
- Federation transport requires external TLS or a private network; the application does not encrypt HTTP traffic.
- Node private keys are stored unencrypted in SQLite metadata.
- macOS and Windows are not in the verified CI matrix.
- No independent security audit has been completed.

Do not treat the candidate as published until the release tag and artifacts have been created after all required checks pass.
