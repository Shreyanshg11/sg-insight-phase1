> **v1.1.0 note:** this document is a historical record from the v1.0.0 release. The current guidance is in the Known limitations section of README.md; where they differ, the newer documents apply.

# SG-Insight — Known Limitations and Release Blockers

**Historical notes as of 2026-11-22, followed by the 2026-12-11 implementation update.** These are not claims that the application has been deployed or validated in production.

## Release blockers

1. **Workspace provenance:** this implementation was made only in an isolated extraction of the supplied RC1 archive; it is not a Git checkout. Reconcile changes onto the authoritative repository before publishing.
2. **Supported toolchain:** final backend suite, frontend lint and production build were not rerun after these changes.
3. **Dependency audit:** npm registry DNS was unavailable. Fresh dependency installation/audit is **NOT VERIFIED**.
4. **Container checks:** Docker was unavailable. Image build, Compose health and restart persistence are **NOT VERIFIED**.
5. **Hosted service verification:** no Render service/account or production endpoint was available. Live HTTPS, CORS, persistent disk, health/readiness and private AI networking remain unverified.
6. **Production operations:** backup restore, retention, performance/load targets, and recovery objectives have not been validated against a live persistent volume.

## Product and architecture constraints

- Account-based ownership and isolation are implemented in the working copy, with operator-provisioned accounts. Roles, public registration and account recovery UI are not implemented. The backend remains single-instance/single-worker; PostgreSQL is not configured.
- Ollama is the default provider; Cloudflare Workers AI is optional. Hosted use requires a reachable configured provider. No live provider test was performed in this task.
- SameSite Strict session behavior requires compatible same-site frontend and API domains; secure cookies require HTTPS.
- Grounding validation rejects unsupported numeric claims by design. A response can return successfully while correctly reporting `grounded=false` when deterministic evidence does not support the model's figures.

## Evidence boundaries

- The 1,051-test backend result, frontend checks, build, E2E and prior security checks are reused evidence, not newly repeated in this handover.
- The fresh focused grounding checks passed (26 tests and 178 related regressions); the live synthetic Ollama scenario produced both a correct rejection of unsupported evidence and a grounded response when source evidence supported the sum.
- No deployment, commit, push, merge, data migration, or modification of `backend/data` was performed.

Track remediation and evidence in `docs/archive/SG_INSIGHT_FINAL_CHECKLIST.md` and `docs/archive/SG_INSIGHT_FINAL_PROGRESS.md`.

## Implementation update — 2026-12-11

- Multi-account login, owner-scoped dataset lookup/mutation/persistence, one-time first-account bootstrap, explicit operator provisioning, and legacy unowned-dataset quarantine have been implemented in the isolated copy. Account isolation tests were added, but could not be run here because the venv lacks pytest and package installation was blocked by registry DNS.
- External Cloudflare prompts are sanitized for raw row samples and common PII, configurable sensitive columns are supported, and the deprecated Workers AI model default was replaced with a currently documented function-calling model. These safeguards do not guarantee removal of all sensitive aggregate data; organizational review remains required.
- Render config now declares a paid single-instance service and a persistent disk at `/app/data`. This is a source configuration only; no paid service was provisioned. Confirm current cost and existing-service identity before syncing.
- The frontend unit suite passed 21 tests earlier in this isolated copy. Its final rerun, backend suite, lint, build, Docker, Render, backup/restore, and live model inference are **NOT VERIFIED**.
- The original repository checkout and its user changes were not touched. The archive includes a `backend/data` directory; retain it only in the isolated private copy and exclude it from handover artifacts.

The authoritative current evidence is in `SG_INSIGHT_V1_IMPLEMENTATION_REPORT.md` and `SG_INSIGHT_DEPLOYMENT_GUIDE.md`.

## Final integration verification — 2026-11-28

- Full backend passed: **1,061 passed, 1 warning** with the repository-pinned dependency set in Python 3.13.15. Focused AI grounding + auth passed: **36 passed, 1 warning**.
- Frontend: **13 passed**, lint **0 errors / 6 warnings**, production build passed using Node 24.21.0/npm 11.19.0.
- The first full-suite attempt used a pre-existing, older dependency environment (FastAPI 0.115.6/Starlette 0.41.3/httpx 0.27.2) and had 4 trusted-proxy test setup failures because that TestClient lacked the `client=` argument. Those tests passed in the isolated pinned-dependency run; no tests were weakened or changed.
- Python 3.12 and Node 22 target versions were not available. Docker image/Compose and live Render checks remain unverified. No deploy or production smoke test occurred.
- Current Render strict same-site cookie/CORS/disk/health configuration remains. The only Render edit adds static response headers matching `frontend/nginx.conf`.
