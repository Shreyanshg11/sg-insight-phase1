# SG-Insight v1.1.0 — Deployment Guide

**Release state: NOT READY.** Multi-account ownership and external-AI safeguards are implemented in this working copy, but the final suite could not be rerun because package registries were unreachable and Docker is absent. Do not deploy this archive as a verified release.

## Deployment requirements

- Use one backend instance with durable storage mounted at `SG_INSIGHT_DATA_DIR` (recommended `/app/data`). SQLite, version files and revocation records must remain on the same persistent volume. Multiple workers/replicas are unsupported because in-memory dataset/model caches are process-local.
- Use HTTPS and compatible same-site frontend/API domains. Cookies remain signed, HttpOnly, Secure in production, and `SameSite=Strict`. Set `CORS_ORIGINS` to exact frontend origins; never use `*` with credentials.
- Production requires `SG_INSIGHT_SESSION_SECRET` (at least 32 random bytes), an active provisioned account or one-time bootstrap token, and `ENVIRONMENT=production`. `SG_INSIGHT_PUBLIC_DEMO=true` is rejected in production.
- Provision additional accounts with `python -m app.core.user_admin create-user <username>` from `backend/`; password entry is interactive. For the first hosted account, set a random `SG_INSIGHT_BOOTSTRAP_TOKEN` of at least 32 bytes in the hosting secret store, complete the UI's one-time setup, then remove the token. The database must still have zero users. Do not enable public registration.
- Legacy datasets with no owner are quarantined. Create and verify a backup, inspect the UUID-only list with `python -m app.core.user_admin list-unowned`, then map each reviewed dataset explicitly with `assign-unowned <dataset_id> <username> --confirm-backup`. Do not bulk-assign or skip review.
- Keep `AI_PROVIDER=ollama` for local/private inference. Cloudflare Workers AI is an optional external provider; it receives sanitized prompts and deterministic tool outputs, which may still contain sensitive aggregate business information. Review the privacy notice, organization-specific redaction names, account terms, model access, limits and pricing before enabling it. No live Cloudflare or Ollama verification was performed for this implementation task.

## Required environment variables

| Variable | Requirement |
| --- | --- |
| `ENVIRONMENT` | `production` on hosted production instances. |
| `SG_INSIGHT_DATA_DIR` | Durable volume path, such as `/app/data`. |
| `SG_INSIGHT_SESSION_SECRET` | Secret-store value, 32+ random bytes. |
| `SG_INSIGHT_BOOTSTRAP_TOKEN` | Temporary 32+ byte secret for first-account setup only; remove after setup. |
| `CORS_ORIGINS` | Comma-separated exact HTTPS frontend origins. |
| `SG_INSIGHT_COOKIE_SECURE` | `true` in production (also enabled automatically by production mode). |
| `AI_PROVIDER` | `ollama` by default; set `cloudflare` only after privacy and cost review. |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Reachable private endpoint and installed model when using Ollama. |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Secret-store values only when using Workers AI. |
| `SG_INSIGHT_AI_REDACT_COLUMNS` | Optional comma-separated organization-specific sensitive column names. |

Never put plaintext passwords, signing secrets, API tokens, or bootstrap tokens in source files, shell history, reports, logs, or archives.

## Verification before release

Use the supported Python and Node versions declared by the project. Run from a clean release checkout:

```powershell
cd backend
python -m pytest -q
cd ..\frontend
npm ci
npm test -- --run
npm run lint
npm run build
```

With Docker available, build using the real configured images and verify Compose startup, `/api/healthz`, `/api/readyz`, frontend `/api` proxying, authentication, upload, logout, and persistence after restart using disposable data. Do not use `down -v` on a volume containing retained data.

Then verify the deployed staging domains, cookie attributes, exact-origin CORS, account isolation, backup/restore, and private AI connectivity. No live Render account, service, production URL, or deployment was accessed for this implementation task.

## Backup and restore

Back up the complete application data directory (SQLite database plus version files) with the supported backup tool, and store the archive in a separate access-controlled location. Keep credentials separate. Record revision, timestamp and integrity result. Restore only into a fresh isolated target first, then verify login, owner-scoped dataset reads, version history and logout revocation. A successful backup command alone is not proof that a restore works.

## Current environment results

- Frontend unit suite: 21 passed earlier in the isolated copy; the final post-change rerun is blocked because `npm ci` could not reach `registry.npmjs.org` (`ENOTFOUND`). Lint/build are not verified for this final copy.
- Backend: Python syntax compilation passed earlier. The isolated virtual environment has no pytest, and package installation could not be completed. Backend regression results are therefore **NOT VERIFIED** for these changes.
- Docker and live Render: **NOT VERIFIED** (Docker and hosting access unavailable).
- Original repository checkout and its uncommitted changes were not modified. The source archive and `backend/data` in the isolated working copy were preserved.
