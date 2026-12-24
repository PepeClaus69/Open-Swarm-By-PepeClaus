# First-release verification checklist

A release is eligible for publication only when every applicable item below is complete for the exact commit being tagged.

## Source and tests

- [ ] Confirm main points to the intended release commit.
- [ ] Python 3.10, 3.11, 3.12, and 3.13 jobs all conclude success.
- [ ] Full unittest suite passes on every matrix version.
- [ ] Compileall completes without syntax errors.
- [ ] Two-node signed federation and result callback integration test passes.
- [ ] Three-node nested federation integration test passes over actual local HTTP servers.
- [ ] Concurrency, idempotency, lease fencing, and durable restart tests pass.
- [ ] No tests were skipped, weakened, or removed to obtain a green result.

## Package and container

- [ ] Source and wheel distributions build successfully.
- [ ] Twine metadata validation passes.
- [ ] Built wheel installs and the openswarm CLI entry point responds.
- [ ] Protected Docker image builds successfully.
- [ ] Container starts with a non-root user and required bearer token.
- [ ] Health endpoint and authenticated Ed25519 node identity endpoint pass.
- [ ] Compose configuration keeps its default host binding on loopback.

## Documentation and security

- [ ] README accurately describes current capabilities and limitations.
- [ ] Protocol, operations, security, and agent integration docs match implementation.
- [ ] Agent instructions do not grant authority to task payloads.
- [ ] No secrets, private keys, local databases, or generated artifacts are committed.
- [ ] Known security limitations are visible; no production/security-audit claims are made.
- [ ] Release notes identify the tested commit and platform matrix.

## Publication

- [ ] Latest CI run has conclusion success; queued, in-progress, cancelled, skipped, or partial runs do not qualify.
- [ ] No required check for the release commit is missing or failing.
- [ ] Create the version tag only after all gates pass.
- [ ] Create GitHub Release notes and attach only artifacts built from that exact tag.
- [ ] Verify the release page and each artifact URL after publication.

A green run validates only the exact commit and environment shown by GitHub Actions. Historical failures remain in Actions history and should not be misrepresented as passing.
