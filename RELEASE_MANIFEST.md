# SG-Insight Beta Release Manifest

## Release
- Version: 1.1.0
- Release type: Private Beta
- Release date: 2026-12-26
- Branch: release/sg-insight-beta-freeze

## Verified checks
- Backend full test suite: 1505 passed, 31 warnings.
- Frontend tests: 39 passed.
- Frontend production build: passed.
- Security-focused tests: 102 passed.
- Gitleaks working-directory scan after fixture cleanup: no findings.
- Copilot grouped analysis: verified.
- Copilot Markdown table rendering: verified.
- Beta backend health/readiness and login: verified.
- Ollama Qwen 2.5 3B inference: verified.

## Security notes
- Historical Git scan previously identified five test-fixture-like findings.
- Current working-directory scan is clean.
- Historical findings have not been removed from Git history.
- Their historical classification must not be interpreted as proof that real credentials were never used.
- No Git history rewrite has been performed.

## Deployment notes
- Beta frontend: http://127.0.0.1:18083
- Backend is internal to the Docker Compose network.
- Compose project: sg-beta
- Persistent data volume: sg-beta-data
- Local Beta deployment is not a public production deployment.

## Release limitations
- Invite-only Beta; not approved for unrestricted public signup.
- Public hosting, hosted inference, abuse protection, upload limits,
  data deletion workflow, monitoring and restore verification remain separate gates.
- Full test/build figures above refer to previously recorded successful runs.
  Re-run them against this exact release workspace before claiming a fresh verification.

## Release approval
- Git commit, tag and push require final staged-diff review.
