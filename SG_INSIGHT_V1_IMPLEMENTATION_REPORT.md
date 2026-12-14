# SG-Insight v1.1.0 — Isolated Implementation Report

**Date:** 2026-12-11
**Verdict:** **PARTIAL — NOT READY FOR DEPLOYMENT**

## Scope and preservation

Implementation was performed in an isolated extraction of `SG-Insight-RC1-Audit.zip`, not in the existing Git checkout. The source archive SHA-256 was recorded as `410901749501EBAE6AE26750FDD85703DDDD593A7196369C44F66747B92C8312`. The original checkout, its uncommitted changes, and the source archive were left untouched. The isolated copy's five packaged `backend/data` files were SHA-256 compared with the source ZIP: **5 files, 0 mismatches**. The release ZIP excludes that directory.

The extracted source has no Git metadata, so branch/HEAD and Git diff validation do not apply to this copy. Port the reviewed files onto the authoritative repository and inspect the resulting repository diff before publishing.

## Implemented changes

- Added individual operator-provisioned accounts, single-use token-gated first-account setup, username/password login, signed account-scoped cookies, and CLI account provisioning. Public registration remains disabled.
- Added owner identity propagation per request and owner checks in the session cache and persistent storage path. Dataset IDs alone no longer grant access to profile, version, restore, mutation, ML, Copilot, report, or deletion routes.
- Added a nullable owner migration for existing datasets. Legacy unowned records remain inaccessible and are never unpickled until an operator reviews a backup and explicitly assigns ownership.
- Preserved persistent SQLite logout revocation and the existing scrypt password hash format. Production rejects public-demo mode; hosted bootstrap tokens are intended to be removed immediately after first-account setup.
- Added external-AI prompt sanitation that removes raw sample/row fields, masks common sensitive column names/group values, redacts common email/phone/SSN patterns, and supports `SG_INSIGHT_AI_REDACT_COLUMNS`. Copilot no longer logs raw tool arguments. This is a best-effort safeguard; aggregates and business facts can still be sensitive.
- Replaced the deprecated Workers AI model default with `@cf/google/gemma-4-26b-a4b-it`. This model is documented in Cloudflare's current [model catalog](https://developers.cloudflare.com/workers-ai/models/) and [function calling guide](https://developers.cloudflare.com/workers-ai/features/function-calling/). No live Cloudflare request was made.
- Updated Render to a single paid service with a 1 GB persistent disk at `/app/data`, `/api/readyz` health check, and operator-supplied exact `CORS_ORIGINS`. No idle cleanup or dataset-count eviction is enabled by default. Render documents that persistent disks require paid services and are limited to a single service instance: [Render persistent disks](https://render.com/docs/disks).
- Updated deployment and privacy guidance to remove public-demo and ephemeral-data deployment instructions. Existing historical reports were preserved; this report records the new results.

## Exact changed files

Modified files:

- `DEPLOYMENT_RUNBOOK.md`
- `Dockerfile.render`
- `README.md`
- `render.yaml`
- `SG_INSIGHT_DEPLOYMENT_GUIDE.md`
- `SG_INSIGHT_KNOWN_LIMITATIONS.md`
- `backend/app/main.py`
- `backend/app/core/auth.py`
- `backend/app/core/persistence.py`
- `backend/app/core/session_store.py`
- `backend/app/engines/cloudflare_client.py`
- `backend/app/engines/copilot_engine.py`
- `backend/tests/test_auth.py`
- `backend/tests/test_final_security_review.py`
- `backend/tests/test_free_deployment.py`
- `backend/tests/test_free_render_hardening.py`
- `backend/tests/test_llm_provider.py`
- `docs/FREE_DEPLOYMENT.md`
- `frontend/src/api/client.js`
- `frontend/src/components/AuthGate.jsx`
- `frontend/src/pages/UploadPage.jsx`

Added files:

- `backend/app/core/data_privacy.py`
- `backend/app/core/request_identity.py`
- `backend/app/core/user_admin.py`
- `backend/tests/test_ai_data_privacy.py`

No application data was deleted. The old verification and handover reports remain in the isolated copy.

## Verification results

| Check | Result |
| --- | --- |
| Python 3.12.10 compilation of `backend/app` and `backend/tests` | **PASS** (`compileall`) |
| Whitespace scan of changed source/docs/tests | **PASS** (0 trailing-whitespace findings in prior verification) |
| Frontend unit tests (`npm test`) | **PASS: 21 passed, 0 failed** in this stabilization run using Node 24.21.0; tests ran without installed frontend dependencies. |
| New account isolation, bootstrap, legacy quarantine, privacy, and updated Render/provider tests | **NOT VERIFIED**; pytest is absent from the isolated Python 3.12 environment. |
| Backend dependency installation | **BLOCKED**; Python 3.12.10/pip 25.0.1 cannot resolve `pypi.org` (`getaddrinfo failed`), and the pip cache has no local wheels. Pip consequently reported no matching FastAPI distribution; pytest/backend tests cannot run offline. |
| Frontend dependency installation | **BLOCKED**; `npm ping --fetch-timeout=8000 --fetch-retries=0` returned `ENOTFOUND registry.npmjs.org`; `node_modules` and npm cache are absent. |
| Frontend lint and production build | **NOT VERIFIED** after changes because dependencies were unavailable. |
| End-to-end browser workflows | **NOT VERIFIED** against this implementation copy. Prior report results apply to an earlier revision only. |
| Docker image/Compose health, proxy and restart persistence | **NOT VERIFIED**; Docker is unavailable. No stand-in image was used. |
| Render live service/configuration | **NOT VERIFIED**; only source configuration was reviewed. No service was created, synced, upgraded, or deployed. |
| Live Ollama inference | **BLOCKED**; Ollama CLI exists, but its local endpoint at `127.0.0.1:11434` refused the connection. |
| Live Cloudflare inference | **BLOCKED**; account ID and API token are unset. Values were not printed. |
| Browser E2E | **BLOCKED**; no browser executable is available on PATH and frontend dependencies are absent. |
| Backup/restore and measured performance (small/medium/large datasets, memory/concurrency) | **NOT VERIFIED**; backend dependencies and a disposable test runtime are unavailable. |
| External security review | **NOT PERFORMED**. |

Commands to resume blocked verification after restoring package/network access:

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements.txt -r requirements-dev.txt
..\.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm ci
npm test
npm run lint
npm run build
```

Docker verification requires Docker Desktop or Docker Engine running, Docker Compose v2, and network access to pull the actual configured `node:22-slim` and `python:3.12-slim` images. Then run `docker compose build`, `docker compose up -d`, verify `/api/healthz` and `/api/readyz`, exercise the `/api` proxy, restart the backend, and confirm disposable test data persists. Do not substitute stand-in images.

For the live Ollama check, start the local service, confirm `ollama list` shows the configured model, then run the repository's AI integration tests with synthetic data. Cloudflare verification requires approved staging credentials and an authorized account; do not place credentials in this archive.

## Release package and limitations

The handover archive is `SG-Insight-v1.0-Implementation-Handover.zip`, saved next to the isolated project folder. It contains current source, tests, deployment documents, historical reports, and this report. It excludes `backend/data`, virtual environments, `node_modules`, caches, build outputs, Git history, environment files, and stale patch artifacts. The original data remains in the isolated project copy and was not altered.

The Render Blueprint now selects a paid plan and disk. Review current plan/disk pricing and confirm the intended existing service before any Blueprint sync; no purchase or service change was made. The runtime remains single-instance/single-worker. Account roles, self-service registration, and account recovery are not implemented. Legacy data requires a deliberate per-dataset ownership decision. External-AI redaction is heuristic and does not make arbitrary aggregate data anonymous.

## Required owner actions before release

1. Reconcile these files into the authoritative Git checkout and review the complete diff, preserving all current user changes.
2. Review Render's current costs and approve any paid plan/disk configuration before syncing.
3. Run the full backend suite, frontend tests, lint and production build in the supported toolchain on the reconciled checkout.
4. On a real Docker host, verify the configured images, Compose health/readiness, same-origin `/api` proxy and persistent restart behavior with disposable data.
5. In approved staging, verify account isolation, bootstrap removal, logout revocation, custom-domain cookies/CORS, backup/restore and the selected private AI provider.
6. Review whether Cloudflare may receive sanitized prompts and aggregate outputs; configure organization-specific sensitive columns if approved.

**Final status: PARTIAL.** The implementation and documentation work is present in the isolated copy, but required regression, build, Docker and live staging verification remain incomplete. This project is not represented as deployment-ready.

## Copilot aggregation stabilization — 2026-12-12

**Root cause:** `get_grouped_aggregation` advertised and implemented only `sum`, and required a numeric `value_column`. The model therefore had no row-count or mean operation available and could select `SUM(CustomerID)` for customer-count questions. The deterministic response renderer was also sum-specific.

**Fix:** the existing read-only tool now supports `count`, `distinct_count`, `sum`, `mean`, `min`, and `max`. `count` without a value column counts records; `distinct_count` requires an entity column. ID-like columns are rejected for `sum`, while other numeric measures remain summable. Deterministic grouped responses render the selected aggregate directly from tool results and continue through the grounding check.

**Changed files for this focused fix:** `backend/app/engines/copilot_engine.py` and `backend/tests/test_copilot_grouped_aggregation.py`.

**Results:** Python 3.12 `py_compile` passed; changed-file whitespace scan passed. Six executable synthetic behavior probes passed (5,862 row count, grouped Segment counts, ID sum rejection, Monetary mean, distinct count, and ordinary numeric sum). Two scripted Copilot response probes passed with `grounded=true` and no unverified figures for the 5,862 total and grouped Segment counts. These use synthetic data and a scripted model response; they do not establish the live dataset count or real-model intent quality. The pytest module could not be run because `pytest` is absent and PyPI DNS access fails. The actual active dataset was not accessed or changed.

**Remaining verification:** run `python -m pytest backend/tests/test_copilot_grouped_aggregation.py backend/tests/test_copilot_grouped_grounding.py -q` after installing the project dependencies. Then run the broader Copilot/G1/G2 regression suite. No Ollama inference was claimed for this focused fix.
