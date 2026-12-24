# Contributing to OPEN-SWARM

Thanks for helping build open, independently operated agent infrastructure.

## Before opening a pull request

1. Open or find an issue describing the change.
2. Keep the change focused and explain the use case.
3. Add or update tests.
4. Run the full suite: `python -m unittest discover -s tests -v`.
5. Update documentation when behavior or setup changes.

## Design principles

- Local-first and operator-controlled.
- No required paid model provider or token.
- Explicit trust; no silent peer enrollment.
- Small, inspectable components.
- Safe defaults and clear failure behavior.
- Reproducible tests without external services.

## Pull requests

Include a concise summary, test output, security implications, and any compatibility impact. Do not include credentials, private keys, tokens, or personal data in commits.
