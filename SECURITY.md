# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report privately through GitHub: **Security → Report a vulnerability** on
[loopmark-opensource/loopmark-agent](https://github.com/loopmark-opensource/loopmark-agent/security/advisories/new).
Include steps to reproduce, the affected version or commit, and the impact you expect.

We aim to acknowledge reports within 3 business days and to ship a fix or mitigation for
confirmed high-severity issues within 30 days. We will credit you in the advisory unless you
prefer otherwise.

## Supported versions

Security fixes land on `main` and `dev`, and in the latest release once releases are published to PyPI.

## How contributions are protected

- Every pull request needs an approving review from a code owner before it can merge into
  `main` or `dev`; approvals are dismissed when new commits are pushed.
- CI for first-time contributors runs only after a maintainer approves it, and fork PRs never
  receive repository secrets. Workflows that run with a write token (`pull_request_target`,
  `issue_comment`) never check out or execute PR code; tests enforce this.
- Every PR is checked by: the **Suspicious code scan** (`scripts/scan_suspicious.py`) on all
  added lines, **Dependency review** for vulnerable or incompatibly licensed packages,
  **CodeQL**, **Bandit**, and **pip-audit**.
- GitHub Actions are pinned to commit SHAs and kept current by Dependabot.
- PyPI releases use Trusted Publishing from a protected `pypi` environment; no API tokens are stored.

## Scope notes for self-hosters

The agent stores leads, CRM contacts, and complaints locally. See the README sections on
**PII when self-hosting**, the REST API **limits**, and the **human gate** for live publishing.
