# Security Policy

## Current status

OPEN-SWARM is an early MVP and is not yet recommended for exposure to the public internet. The initial protocol is intentionally small and has not undergone an independent security audit.

## Safe deployment

- Bind to loopback unless remote access is intentional.
- Set a strong `OPENSWARM_TOKEN` for any shared environment.
- Protect each node data directory and its backups: the SQLite metadata contains the Ed25519 private key in raw, unencrypted form.
- Verify remote Ed25519 fingerprints out of band before pinning peers.
- Use HTTPS through a trusted reverse proxy for remote traffic.
- Federated task submissions and result callbacks use Ed25519 signatures from pinned peers with timestamp, nonce replay protection, and destination-node audience binding. Other administrative and worker-control endpoints still use bearer-token authentication.
- Protect node private keys and verify peer fingerprints out of band before trusting them. Key rotation and revocation are not implemented.
- Restrict network access with firewall rules or a private overlay network.
- Register only peers you explicitly trust.
- Do not let untrusted task payloads execute shell commands or code.
- Keep node data directories private and backed up.

## Reporting a vulnerability

Please do not publish exploitable details in a public issue. Contact the repository maintainer privately through GitHub's security advisory feature. Include affected versions, impact, and a minimal reproduction where possible.

We will acknowledge reports and work toward a fix before public disclosure.
