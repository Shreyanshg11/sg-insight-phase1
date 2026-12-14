# SG-Insight v1.1.0 — Deployment Runbook

**Release status: NOT READY.** The implementation copy has not passed a final backend suite, frontend lint/build, Docker check, or live hosting validation. This is a release checklist, not deployment evidence.

## Before provisioning

1. Review current Render plan and persistent disk pricing. `render.yaml` declares one paid single-instance service with a 1 GB disk mounted at `/app/data`; syncing may incur charges. No service was created or changed.
2. Confirm a backup plan for SQLite and version files, an approved recovery target, data retention policy, and an accountable operator.
3. Generate `SG_INSIGHT_SESSION_SECRET` and temporary `SG_INSIGHT_BOOTSTRAP_TOKEN` with a cryptographically secure generator; keep both in the hosting secret store. Never store the plaintext account password in shell history or repository files.
4. Configure HTTPS, exact same-site frontend/API hostnames, and exact `CORS_ORIGINS`. Preserve `HttpOnly`, `Secure`, `SameSite=Strict` cookies.
5. Review whether Cloudflare Workers AI is approved for the data. Default to Ollama; if Cloudflare is selected, inspect redaction behavior and test with synthetic data first.

## First account and dataset migration

1. Set the temporary bootstrap token before starting a new empty account database.
2. Complete first-account setup through the UI; verify login and logout. Remove the bootstrap token immediately after setup.
3. Provision later accounts using `python -m app.core.user_admin create-user <username>` with interactive password entry.
4. Existing rows with no `owner_id` are quarantined. Back up and verify first, list UUIDs with `python -m app.core.user_admin list-unowned`, review ownership with the data owner, then map only individually approved IDs with `assign-unowned <dataset_id> <username> --confirm-backup`.

## Validation gates

On a clean checkout with supported Python/Node toolchains, run the backend suite, frontend tests, lint and production build. With Docker available, build the actual configured base images and verify Compose health/readiness, API proxying, owner isolation, logout revocation and storage persistence across a restart using disposable data. On staging, verify custom-domain cookies/CORS, account setup, backups and restore, rate limits, and the selected AI provider.

Never run `docker compose down -v` against retained data. Preserve SQLite and version files as one consistent backup. Restore into a new empty target, verify `/api/readyz`, login, dataset reads, owner separation, and logout revocation before considering recovery complete.

## Evidence for this implementation task

| Check | Result |
| --- | --- |
| Original checkout/data preservation | PASS; implementation ran in an extracted copy |
| Python syntax compilation | PASS earlier in the isolated copy |
| Frontend unit tests | 21 passed earlier; final rerun blocked by npm registry DNS (`ENOTFOUND`) |
| Backend regression suite | NOT VERIFIED; pytest absent in the isolated venv and dependency install unavailable |
| Frontend lint / build | NOT VERIFIED after changes; dependencies unavailable |
| Docker image/Compose | NOT VERIFIED; Docker unavailable |
| Render YAML/configuration | Static review only; no service/account access and no deployment |
| Live staging, backup/restore, Ollama/Cloudflare inference | NOT VERIFIED |
