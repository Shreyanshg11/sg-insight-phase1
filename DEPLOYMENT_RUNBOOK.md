# SG-Insight v1.1.0 — Deployment Runbook

> **Status: UNVERIFIED.** Nothing in this runbook has been executed against Docker, Nginx, GitHub Actions or Render
> (no such environment was available during release testing). Treat every step as a checklist to *prove*, and record
> the result in the table at the end. The application itself (backend, frontend build, real-browser UI) was verified
> locally without containers; see `VERIFICATION_REPORT_v1.1.0.md`.

SG-Insight is a **single-operator, single-instance** application. Run exactly one backend process/container with one
persistent data directory. Do not scale horizontally.

## 0. Common prerequisites

1. Create the operator password hash (prompted, not echoed): `cd backend && python -m app.core.auth --hash-password`
   → copy the printed `scrypt$...` value into `SG_INSIGHT_AUTH_PASSWORD_HASH`.
2. Generate a signing key (>= 32 bytes): `python -c "import secrets; print(secrets.token_urlsafe(48))"` → `SG_INSIGHT_SESSION_SECRET`.
3. Keep both in your host's secret store or an untracked `.env`. Never commit them.
4. Production requires `ENVIRONMENT=production`, `SG_INSIGHT_COOKIE_SECURE=true`, HTTPS, and an exact `CORS_ORIGINS`.
   The backend refuses to start in production without the hash and secret.

## 1. Docker Compose (self-hosted)

```bash
# create an untracked .env next to docker-compose.yml, e.g.:
#   ENVIRONMENT=production
#   SG_INSIGHT_AUTH_PASSWORD_HASH=scrypt$...
#   SG_INSIGHT_SESSION_SECRET=<random 48+ chars>
#   SG_INSIGHT_COOKIE_SECURE=true          # only when users reach the site over HTTPS (terminate TLS in front of nginx)
#   CORS_ORIGINS=https://sg-insight.example.com
docker compose build
docker compose up -d
```

Verify (each must pass before calling the deployment good):

| # | Check | Command / action | Expected |
|---|---|---|---|
| 1 | Containers healthy | `docker compose ps` | `backend` healthy, `frontend` up |
| 2 | Readiness through Nginx | `curl -i http://localhost:8080/api/readyz` | 200 |
| 3 | Liveness | `curl -i http://localhost:8080/api/healthz` | 200 |
| 4 | Frontend served | open `http://localhost:8080` | Sign-in page (login enabled) |
| 5 | Auth enforced | `curl -i http://localhost:8080/api/dataset/ml/predict -X POST -d '{}' -H 'Content-Type: application/json'` | 401 |
| 6 | Backend not exposed | `curl -m 3 http://localhost:8000/api/readyz` | connection refused |
| 7 | Upload through proxy | sign in, upload a CSV of a few MB | succeeds (limit 50 MB; nginx `client_max_body_size 51M`) |
| 8 | Report downloads through Nginx | train a model, download HTML and XLSX reports | files `ml_evaluation_report.html/.xlsx`, correct MIME, open correctly |
| 9 | Persistence | `docker compose restart backend`, reload | datasets still listed; (trained models are intentionally gone — retrain) |
| 10 | Rate-limit identity | confirm clients are not all sharing one bucket (`SG_INSIGHT_TRUST_PROXY`, nginx pinned to `172.28.0.10`) | per-client limits |

Data lives in the named volume `sg-insight-data` (`/app/data`). **`docker compose down -v` deletes it** — back up first.

**Backup / restore**

```bash
docker compose exec backend python -m app.core.backup create /tmp/sg-insight-backup.zip
docker compose cp backend:/tmp/sg-insight-backup.zip ./sg-insight-backup.zip              # copy it off the host
# restore into a NEW empty directory/volume, never over live data:
python -m app.core.backup restore sg-insight-backup.zip /path/to/new-data-dir
```

Restore refuses a non-empty target. After restoring, point `SG_INSIGHT_DATA_DIR` at it and confirm `/api/readyz`.

**Update / rollback:** take a backup, `git pull` (or unpack the new release), `docker compose build && docker compose up -d`.
To roll back, redeploy the previous release and, if needed, restore the backup into a new volume.

## 2. Render

`render.yaml` defines a Docker backend (paid single instance + 1 GB disk at `/app/data`) and a static frontend.

**Cookie constraint:** the session cookie is `Secure`, `HttpOnly`, `SameSite=Strict`. `*.onrender.com` subdomains are
different sites, so login fails across them (and the backend refuses to start with an `onrender.com` CORS origin).
Use **custom domains on one registrable domain**: `app.example.com` (frontend) and `api.example.com` (backend).

1. Create a Blueprint from the repository; Render reads `render.yaml`.
2. Add the custom domains `api.example.com` (backend) and `app.example.com` (frontend) and configure DNS.
3. Backend env: `CORS_ORIGINS=https://app.example.com`, `SG_INSIGHT_AUTH_PASSWORD_HASH=<hash>`; `SG_INSIGHT_SESSION_SECRET` is generated; `ENVIRONMENT=production`, `SG_INSIGHT_COOKIE_SECURE=true`, `SG_INSIGHT_DATA_DIR=/app/data` are preset.
4. Frontend env (build time): `VITE_API_URL=https://api.example.com`. Redeploy the frontend after changing it.
5. Verify with the same checks as table above, using the real URLs (readyz on `https://api.example.com/api/readyz`; sign in at `https://app.example.com`; upload; train; download both reports; logout).
6. Take regular backups; Render disks are not backups. Ollama is optional and needs a reachable private server.

## 3. Verification record (fill in during deployment)

| Item | Result | Date | By |
|---|---|---|---|
| Docker build (backend, frontend) | NOT RUN | | |
| Compose up + checks 1–10 | NOT RUN | | |
| GitHub Actions run | NOT RUN | | |
| Render deploy + checks | NOT RUN | | |
