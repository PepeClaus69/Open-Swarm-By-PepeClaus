# Operations guide

## Run locally

```bash
python -m openswarm init --data-dir ./.openswarm
OPENSWARM_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
  python -m openswarm serve --data-dir ./.openswarm --host 127.0.0.1 --port 8765
```

Use the same token in the CLI environment when accessing protected routes:

```bash
export OPENSWARM_TOKEN='your-secret'
python -m openswarm status
python -m openswarm submit "Example task"
python -m openswarm claim --worker-id worker-a
```

## Run with Docker Compose

Copy `.env.example` to `.env`, replace the placeholder with a strong random secret, then:

```bash
docker compose up --build -d
docker compose logs -f
docker compose down
```

The compose file binds the published port to host loopback by default. Put a TLS reverse proxy or private overlay in front of the node before remote use. Do not commit `.env`.

## Run two local nodes

Start two terminals with separate data directories and ports. Each node can use a different strong token; signed peer task submissions do not require a shared token. The examples below use the same token only to keep the local demo short:

```bash
export OPENSWARM_TOKEN='replace-with-a-long-random-secret'
python -m openswarm serve --data-dir ./.node-a --host 127.0.0.1 --port 8765
```

```bash
export OPENSWARM_TOKEN='replace-with-a-long-random-secret'
python -m openswarm serve --data-dir ./.node-b --host 127.0.0.1 --port 8766
```

Retrieve both node fingerprints and compare them through a separate trusted channel. Pin each identity on the opposite node. If the nodes use different tokens, pass `--token` for the local node and `--peer-token` for the remote identity lookup:

```bash
python -m openswarm status --url http://127.0.0.1:8765
python -m openswarm status --url http://127.0.0.1:8766
python -m openswarm peer-add http://127.0.0.1:8766 --name node-b --expected-fingerprint NODE_B_FINGERPRINT --url http://127.0.0.1:8765
python -m openswarm peer-add http://127.0.0.1:8765 --name node-a --expected-fingerprint NODE_A_FINGERPRINT --url http://127.0.0.1:8766
python -m openswarm submit "work for node b" --to-peer http://127.0.0.1:8766 --identity-dir ./.node-a
```

The receiving node owns the forwarded task. Federation submissions are signed by the sending node's local Ed25519 key and accepted only if that key is pinned by the receiver. Each request includes an idempotency key; reuse the same `--idempotency-key` value when retrying a submission whose response was lost. The receiving node persists a result callback in its SQLite outbox when the task completes. A background dispatcher signs and retries the callback until the origin accepts it or the event reaches its 20-attempt dead-letter limit. On the originating node, use `python -m openswarm origins --data-dir ./.node-a` and `python -m openswarm origin-status ORIGIN_TASK_ID --data-dir ./.node-a` to inspect progress. On the receiving node, use `python -m openswarm outbox --data-dir ./.node-b`; retry a dead callback with `python -m openswarm outbox-retry OUTBOX_ID --data-dir ./.node-b`. The `submit --to-peer` command reads the sender identity from `--identity-dir` (default `./.openswarm`); this must be the same data directory used by the sender node.

## Backups and recovery

- Stop the node before making a raw filesystem copy of its data directory, or use SQLite's online backup API.
- Preserve the database file and its WAL state as a consistent unit.
- Keep tokens out of source control, logs, issue reports, and task payloads.
- Treat the node's SQLite database as a private-key secret: it contains the Ed25519 private key in raw, unencrypted form. Restrict data-directory access and protect backups.
- Verify peer fingerprints out of band before trusting a remote node. Key rotation and signed authentication for the remaining administrative and worker-control routes are not implemented yet.
- After restoring a node, verify `status`, `tasks`, and `peers` before reconnecting it.
- A task defaults to three total claims. API clients may set `max_attempts` from 1 to 20 when submitting work.
- If a worker lease expires, a different worker may reclaim the task while attempts remain. Once the limit is exhausted, the task is marked `failed` with a lease-exhaustion error.
- A worker cannot renew or finish after its lease expires. Workers should stop work promptly when renewal fails; external side effects should still use idempotency keys because a lease can expire while an adapter is running.
- Explicit adapter-reported task errors are terminal in this version. The result-callback outbox has its own retry and dead-letter lifecycle.

## Monitoring

The current `/health` endpoint is a liveness check only. It does not certify peer reachability, queue health, disk capacity, or worker availability. Production monitoring should separately probe these dependencies.
