# SG-Insight

> **Version 1.1.0 (release candidate).** Multi-account authentication and per-user dataset ownership are implemented in this working copy, with operator-provisioned accounts and legacy data quarantined until explicitly mapped. Provider adapters support local Ollama and optional Cloudflare Workers AI. **The account-isolation suite, production build and deployment must pass before release; no production deployment is claimed.**

SG-Insight is a local-first data analysis workbench. It provides profiling, data quality checks, human-confirmed cleaning, version history, analytics, supervised ML, charts, reports, and optional AI explanations. Statistical profiling, analytics, ML, cleaning, and exports run without an AI service.

## Features

- **Data intake:** CSV/XLSX upload with size, row and column limits; bundled sample datasets.
- **Profiling and quality:** column profiles, quality score, warnings, health dashboard, risk/readiness panels.
- **Human-confirmed cleaning:** every change is previewed and confirmed; linear version history with undo, compare, restore and export. Cleaning recommendations can be reviewed, dismissed and restored.
- **Copilot:** investigation-goal driven proposals that apply only after explicit confirmation (optional Ollama explanations).
- **EDA and analytics:** distributions, relationships, category and correlation analysis, filtering, feature engineering.
- **Visualization:** chart recommendations (histogram, bar, line, scatter, box, heatmap), pinned dashboard, chart explanations, and a **pie/donut chart builder** on the Visualization tab ("Create a pie chart": choose a column with 8 or fewer distinct values, then explain or pin it like any chart). The 8-category limit is enforced by the backend (`POST /api/dataset/chart-preview`, dashboard pin and explain).
- **Supervised ML:** classification and regression (random forest, logistic/linear regression) with held-out evaluation, cross-validation, leakage checks and feature importance. Boolean (true/false) feature columns are supported and encoded identically for training and prediction. A trained model can **predict new rows** from a generated form, and the evaluation can be downloaded as an **HTML or XLSX report**. The model is cached in memory only, for the dataset version it was trained on; cleaning, undo or restore requires retraining.
- **Reports:** analysis report export as Markdown, HTML, PDF or Jupyter notebook.
- **Appearance:** light/dark theme toggle in the top bar. Charts and all UI colours come from CSS variables, so both themes are consistent. Only an explicit choice is saved in the browser; before that the app follows the OS preference.
- **Operations:** local-development auth, provisioned user accounts, owner-scoped datasets, per-client rate limits, backup/restore CLI, readiness probes, opt-in owner-scoped idle cleanup.

## Requirements

- Python 3.12 (the version the test suite and `backend/constraints.txt` were verified on and the Docker image uses). 3.13+ is allowed by the pinned packages' metadata but untested. Python 3.10/3.11 are not supported with the pinned set (numpy, scipy and others require 3.12+).
- Node.js 22 LTS and npm
- Optional local [Ollama](https://ollama.com/) for AI features
- Windows, macOS, or Linux for local development; Docker Compose for container use

## Local installation and startup

Open two terminals from the repository root.

### Backend

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

On macOS/Linux, create and activate the venv with `python3 -m venv .venv` and `source .venv/bin/activate`.

### Frontend

```powershell
cd frontend
npm ci
npm run dev
```

Open the local address printed by Vite. The development frontend uses `http://localhost:8000` for the API. To point it elsewhere, set `VITE_API_URL` before building. Browser API calls include credentials for the optional operator session.

## Local Ollama setup

Install Ollama, start its local service, and fetch the configured model:

```powershell
ollama pull qwen2.5:3b
```

The backend defaults to `OLLAMA_BASE_URL=http://localhost:11434`, `OLLAMA_MODEL=qwen2.5:3b`, and `OLLAMA_TIMEOUT=180`. Set these environment variables before starting the backend to use another local/private Ollama endpoint or model. Ollama is the default. Optional Cloudflare Workers AI is selected with `AI_PROVIDER=cloudflare`; there is no automatic provider or paid-service fallback. The Cloudflare default is `@cf/google/gemma-4-26b-a4b-it`; verify account access, model terms, limits and pricing before enabling. Live Cloudflare inference has not been verified in this environment.

When Cloudflare is selected, the adapter sends the conversation prompt and deterministic tool results to Cloudflare. Before transmission it removes raw `sample_values`, row-level outlier `points` and row previews, masks common sensitive column labels and group values, and redacts obvious email/phone/SSN strings. Aggregate results needed to answer a question may still contain sensitive business information. Add organization-specific column names to `SG_INSIGHT_AI_REDACT_COLUMNS`, or keep `AI_PROVIDER=ollama` for local inference. The upload screen displays an external-AI notice when Cloudflare is configured.

If Ollama is stopped or the model is missing, `/api/ai/status` reports the state and AI features return an actionable error. Deterministic analysis and exports remain available.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local or privately reachable Ollama service. |
| `OLLAMA_MODEL` | `qwen2.5:3b` | Installed Ollama model tag. |
| `OLLAMA_TIMEOUT` | `180` | Maximum Ollama request duration in seconds. |
| `SG_INSIGHT_DATA_DIR` | `backend/data` | SQLite and version-file directory; hosted deployments must mount durable storage here. |
| `CORS_ORIGINS` | Local Vite ports | Comma-separated exact frontend origins; never use `*` with credentials. |
| `ENVIRONMENT` | unset | Set to `production` to require authentication and production cookie settings. |
| `SG_INSIGHT_AUTH_PASSWORD_HASH` | unset | Legacy local single-operator compatibility only; remove after hosted accounts are provisioned. Never store the raw password here. |
| `SG_INSIGHT_SESSION_SECRET` | unset | At least 32 random bytes used to sign expiring session cookies. |
| `SG_INSIGHT_BOOTSTRAP_TOKEN` | unset | One-time secret (32+ bytes) for first-account setup; remove after the first account is created. |
| `AI_PROVIDER` | `ollama` | `ollama` or `cloudflare`; invalid provider names fail closed. |
| `CLOUDFLARE_ACCOUNT_ID` | unset | Cloudflare account identifier used only by the Cloudflare adapter. |
| `CLOUDFLARE_API_TOKEN` | unset | Cloudflare Workers AI token; store only in the runtime secret manager. |
| `CLOUDFLARE_AI_MODEL` | `@cf/google/gemma-4-26b-a4b-it` | Cloudflare model ID; availability and pricing depend on account/model. |
| `CLOUDFLARE_AI_TIMEOUT` | `90` | Per-request timeout in seconds. |
| `SG_INSIGHT_AI_REDACT_COLUMNS` | empty | Comma-separated custom column names redacted before external AI calls. |
| `SG_INSIGHT_COOKIE_SECURE` | inferred | Set `true` behind HTTPS. Production and Render always require Secure cookies. |
| `SG_INSIGHT_RATE_LIMIT_ENABLED` | `true` | Disable only in isolated automated tests. |
| `VITE_API_URL` | `http://localhost:8000` | Frontend API origin, inlined at build time. Use empty for same-origin reverse proxy. |
| `SG_INSIGHT_SESSION_TTL_HOURS` | `0` (off) | Opt-in: delete datasets idle longer than this many hours (minimum effective value 1). Authentication/revocation data is never touched. **Take a backup before enabling.** |
| `SG_INSIGHT_MAX_SESSIONS` | `0` (off) | Opt-in cap on stored datasets per owner; excess idle datasets may be removed after the configured idle threshold. Back up first. |
| `SG_INSIGHT_ALLOW_ONRENDER_ORIGIN` | unset | Only set after verifying a same-origin `/api` route. Otherwise production refuses an `*.onrender.com` CORS origin (see Deployment). |
| `SG_INSIGHT_TRUST_PROXY` | unset (off) | Opt-in. When true, the client IP for rate limits is read from `X-Real-IP`, but only for requests whose direct peer is listed in `SG_INSIGHT_TRUSTED_PROXIES`. Never enable it when the backend port is reachable by untrusted clients. |
| `SG_INSIGHT_TRUSTED_PROXIES` | unset | Comma-separated addresses/CIDRs of your reverse proxy (required with `SG_INSIGHT_TRUST_PROXY`; `0.0.0.0/0` is refused at startup). |
| `LOG_LEVEL` | `INFO` | Python logging level. Unhandled errors are logged server-side and returned to clients as a generic JSON 500. |
| `SG_INSIGHT_LOG_LEVEL` | `INFO` | Log level for the `sg_insight` logger. |
| `SG_INSIGHT_PROPOSAL_TTL_SECONDS` | `1800` | Lifetime of unconfirmed Copilot proposals. |
| `SG_INSIGHT_MAX_SESSION_MEMORY_MB` | `768` | Per-dataset in-memory size limit across versions. |
| `SG_INSIGHT_MIN_FREE_DISK_MB` | `100` | Writes are refused below this much free disk. |
| `RENDER` | unset | Set automatically by Render; forces production behaviour (auth, Secure cookies, rate-limit proxy handling). |

### Accounts and dataset ownership

Production and Render require a signing secret and at least one active account. Accounts are provisioned by an operator; there is no public registration. From `backend/`, with `SG_INSIGHT_DATA_DIR` pointed at the service's persistent data directory, provision an account:

Create the first account using a one-time secret set in `SG_INSIGHT_BOOTSTRAP_TOKEN`:

```powershell
cd backend
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set the generated value in the hosting secret manager before startup. The sign-in page accepts it once to create the first account and immediately establishes that account's session. Remove the token afterward. For local provisioning and subsequent accounts, run `python -m app.core.user_admin create-user <username>` from `backend/`; it prompts twice without echoing the password and stores only its scrypt hash in SQLite. Provision a distinct account for each person. Remove `SG_INSIGHT_AUTH_PASSWORD_HASH` after the database contains individual accounts; production refuses to run both modes together. Generate a separate session-signing key and store it in a secret manager, for example:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set `ENVIRONMENT=production`, `SG_INSIGHT_COOKIE_SECURE=true`, and exact `CORS_ORIGINS` values for a hosted service. Signed HttpOnly SameSite=Strict cookies expire after eight hours; login is rate limited. The signed session identity is derived server-side. Dataset IDs are not authorization: each lookup, mutation, export and delete is checked against the owner in the session. Existing SQLite rows without an owner remain quarantined and inaccessible. To review them without opening pickle files, stop the service, take and verify a backup, then run `python -m app.core.user_admin list-unowned`; map an individual reviewed ID only with `assign-unowned <dataset-id> <username> --confirm-backup`. Unassigned records remain untouched and inaccessible. Production refuses `SG_INSIGHT_PUBLIC_DEMO=true`.

## Docker Compose

For local self-hosting:

```powershell
docker compose up --build
```

Open `http://localhost:8080`. The frontend reverse proxy is the only published service; backend port 8000 stays on the internal Compose network. Dataset storage is in the named `sg-insight-data` volume and survives normal restarts and `docker compose down`. `docker compose down -v` removes that volume; take a backup first. The containerized backend reaches host Ollama at `http://host.docker.internal:11434` by default.

For a trusted deployment, configure the authentication variables and HTTPS termination before exposing the frontend. Do not publish the backend port directly to the Internet.

### Rate limits behind nginx (trusted proxy)

Without proxy trust, every user behind the nginx container would share one login/API rate-limit bucket (the proxy's IP). The compose file therefore enables `SG_INSIGHT_TRUST_PROXY` and trusts exactly one address: nginx, pinned to `172.28.0.10` on a dedicated network (`SG_INSIGHT_TRUSTED_PROXIES`). nginx overwrites `X-Real-IP` and `X-Forwarded-For` with the address it actually saw and strips `Forwarded`, `True-Client-IP` and `CF-Connecting-IP`. The backend uses `expose` only, so it is not published to the host or a public network, and it believes only `X-Real-IP` from the trusted address; spoofed headers from any other peer are ignored. If you put another load balancer in front of nginx, nginx will see that balancer's address, not the user's: configure nginx's `real_ip` module for it and keep the trusted list accurate. The backend code default is trust disabled.

## Storage, recovery, and limits

SQLite metadata and versioned DataFrames are stored under `SG_INSIGHT_DATA_DIR`; the default local path is `backend/data`. Current persistence is single-process SQLite plus locally written version files. Do not run multiple backend workers or replicas against this store. Backups must include the SQLite database and the complete `versions/` directory from one consistent snapshot.

Create a checksummed archive and restore it to a new empty directory:

```powershell
cd backend
python -m app.core.backup create ..\sg-insight-backup.zip
python -m app.core.backup restore ..\sg-insight-backup.zip ..\restored-data
```

Restore refuses to overwrite a non-empty directory. Before recovery, stop the application, preserve the existing data directory, restore to a new location, verify `/api/readyz`, and then point `SG_INSIGHT_DATA_DIR` to the restored location. Keep encrypted, off-host backup copies and test restoration periodically.

Upload limits: 50 MB compressed upload, 250 MB expanded XLSX, 1,000,000 rows, 500 columns, and 512 MB estimated in-memory table size. CSV dimensions are preflighted before Pandas reads the table. XLSX macros are rejected. Supervised ML is bounded to 100,000 rows, 30 selected features, 100 categories per feature, and a capped class count. Each dataset session is limited to 100 versions and an estimated 768 MB across retained dataframes. A 100 MB free-space reserve blocks writes when storage runs low. These are per-session limits, not a global storage quota; monitor the persistent volume and maintain backup capacity.

The store uses Python pickle files for internally generated DataFrames. Never allow untrusted users or processes to write into the storage directory. Restrict filesystem permissions and back it up as sensitive data. Multi-tenant hosting should migrate this format to a non-executable data format and use an ownership-aware database design before launch.

## Architecture and project structure

```
backend/   FastAPI app (app/main.py). routers/ = HTTP layer, engines/ = analysis, ML, reports and charts,
           core/ = sessions, auth, persistence (SQLite + pickle), rate limits, backup, model cache, export safety.
           tests/ = pytest suite.   Dockerfile, requirements*.txt, constraints.txt
frontend/  React + Vite + Tailwind. src/components/* (workbench tabs), src/api/client.js, src/lib/* (pure helpers + node tests).
           e2e/ = jsdom UI check (run-e2e.*) and the real-browser script (browser-e2e.cjs).   Dockerfile, nginx.conf
.github/workflows/ci.yml   backend tests, frontend lint/test/build/e2e, docker build (not yet run on GitHub)
docker-compose.yml, render.yaml, DEPLOYMENT_RUNBOOK.md
```

Single backend process: datasets are isolated by owner in SQLite metadata and persisted as pickle version files under `SG_INSIGHT_DATA_DIR`. Horizontal/multi-worker scaling is unsupported; SQLite and the in-memory caches must remain on one instance. The Render Blueprint uses a paid single-instance service with a persistent disk; syncing it may create a billable service and disk. Review current plan pricing before syncing.

## ML model lifecycle

- Training (`POST /api/dataset/train-model`) fits on a training split, evaluates on a held-out split and caches **one model per dataset in memory** (20 datasets maximum, least recently used evicted).
- A cached model is valid only for the exact dataset version it was trained on, tracked by version number **and** the data object, because version numbers are reused after undo. Cleaning, undo, restore or deletion makes it stale: `/ml/predict` answers 409 "Retrain before predicting".
- Deleting or purging a dataset evicts its model. Models are **never written to disk** (no pickled model files) and are lost on restart; they are not in backups. Retrain after a restart.
- `/ml/report` reuses the cached evaluation only for identical settings and unchanged data; otherwise it re-runs the same deterministic evaluation. Reports never modify data or the cached model.

## Security notes

- **Authentication:** individually provisioned scrypt accounts, signed HttpOnly SameSite=Strict cookies with persistent logout revocation. The only initial setup is a single-use, secret-token-gated bootstrap; public registration is absent. Protected routes use the server-side account identity.
- **Ownership:** every API route that accesses a dataset first resolves it through the owner-scoped session store. Legacy rows with `owner_id IS NULL` stay quarantined until an operator explicitly maps a reviewed dataset after backup.
- **Origin check:** state-changing requests from a non-allowed `Origin` are rejected (403) when login is enabled; CORS grants only `CORS_ORIGINS`.
- **Exports:** CSV/XLSX exports and ML XLSX reports neutralise spreadsheet formula injection (text starting with `=`, `@`, or `+`/`-` followed by non-numeric text is prefixed with a quote). HTML reports escape all dataset-derived text; PDF report text is escaped for ReportLab.
- **Input handling:** dataset ids must be UUIDs (no path or SQL use of raw ids), uploads are type/size/row/column limited, request bodies are capped, and 5xx responses are generic.
- **Storage trust:** version files remain Python pickles. The API checks owner metadata before loading a version, but the storage directory must remain service-owned and inaccessible to untrusted writers because pickle is executable on load.
- **Secrets:** never commit `.env`; set `SG_INSIGHT_SESSION_SECRET`, first-account bootstrap token, and Cloudflare/Ollama credentials (if used) only in the host's secret store. Remove the bootstrap token after account setup. Back up the full data directory before migrations or idle cleanup.
- This is a code-level review with regression tests. **No penetration test or external security audit has been performed**, and no certification is claimed.

## Tests and quality checks

```powershell
cd backend
python -m pytest -q          # run the current checked-out suite
cd ..\frontend
npm test                     # run the current frontend unit suite
npm run lint                 # oxlint: 0 errors (7 pre-existing warnings)
npm run build                # production bundle
npm run test:e2e             # jsdom UI check against a live local backend (not a real browser)
```

The shell wrapper behind `test:e2e` is intended for Git Bash/WSL.

### Real-browser E2E (headless Chromium)

`frontend/e2e/browser-e2e.cjs` drives the real built app in headless Chromium: login (wrong then correct password), upload, cleaning, EDA, pie chart create/explain/pin, dashboard, ML train and predict with a boolean feature, HTML and XLSX report downloads (filename, MIME, content), stale-model message, light/dark toggle and refresh persistence, and logout. It is deliberately outside `npm test` and CI so the project gains no new dependency; its header lists the exact setup (`puppeteer-core` + `@sparticuz/chromium` installed in a scratch directory, backend with login enabled, frontend built with `VITE_API_URL` and served by `vite preview`).

`.github/workflows/ci.yml` runs the backend tests, frontend lint/test/build/e2e and `docker compose build` on every push and pull request. It has not yet been executed on GitHub.

## Verification status

`VERIFICATION_REPORT_v1.1.0.md` is historical evidence for its recorded source revision and environment. The multi-account and external-AI privacy changes in this isolated implementation copy have not passed a final rerun of the backend suite, lint, or production build. See `SG_INSIGHT_DEPLOYMENT_GUIDE.md` and `SG_INSIGHT_V1_IMPLEMENTATION_REPORT.md` for current evidence. No production deployment is claimed.

| Item | Status |
|---|---|
| Backend tests, frontend unit tests, lint, production build, jsdom e2e | Historical PASS in the cited report; not rerun against this implementation copy |
| Real-browser E2E in headless Chromium | Historical PASS 18/18 against a prior source revision; not rerun against this implementation copy |
| Live backend start, `/api/readyz`, backup/restore CLI round trip | Historical PASS in the cited report; not rerun against this implementation copy |
| `docker compose build/up`, Dockerfiles, `nginx.conf`, report downloads through Nginx | **BLOCKED** (no Docker or Nginx in the test environment) |
| GitHub Actions workflow run | **BLOCKED** (no repository access) |
| Render + external AI deployment | **NOT TESTED on live hosts**; see `SG_INSIGHT_DEPLOYMENT_GUIDE.md` |
| Firefox/Safari, mobile, accessibility audit, load testing, penetration test | NOT TESTED |

## Deployment

Deployment is **not ready or verified**. Use a single backend instance with durable storage for account/session metadata and dataset versions, HTTPS, compatible custom same-site domains, and exact-origin CORS. Configure individual accounts; production public-demo mode is disabled. See [`SG_INSIGHT_DEPLOYMENT_GUIDE.md`](SG_INSIGHT_DEPLOYMENT_GUIDE.md) and [`docs/FREE_DEPLOYMENT.md`](docs/FREE_DEPLOYMENT.md). Do not use ephemeral storage for real user datasets.

| Variable | Default | Purpose |
|---|---|---|
| `SG_INSIGHT_SERVE_FRONTEND` | unset | `true`: this backend also serves the built UI (`SG_INSIGHT_STATIC_DIR`, default `/app/static`) and trusts its own `RENDER_EXTERNAL_URL` as origin. |
| `SG_INSIGHT_SESSION_SECRET` | none | Required in production; use a high-entropy secret-store value of at least 32 bytes. |
| `SG_INSIGHT_BOOTSTRAP_TOKEN` | none | Temporary secret-store token for one-time first-account setup; remove after setup. |
| `SG_INSIGHT_DATA_DIR` | platform default | Mount a durable volume here for SQLite account/session records and dataset version files. |
| `AI_PROVIDER` | `ollama` | Optional `cloudflare` uses an external service; review data handling, model access and cost first. |
| `OLLAMA_API_KEY` | unset | Bearer token sent to a remote/private Ollama host. |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the model loaded between questions. |
| `OLLAMA_MAX_CONCURRENCY` / `OLLAMA_QUEUE_WAIT` | `1` / `120` | Questions run at a time / seconds a waiting question queues before a "busy" message. |
| `SG_INSIGHT_OLLAMA_KEEPWARM_MINUTES` | `0` | Ping the Ollama host every N minutes so a free host stays awake. |

Provision later user accounts with `python -m app.core.user_admin create-user <username>` from `backend/`. The bootstrap token is single use and is not an account password. Legacy rows without an owner remain quarantined until manually reviewed and mapped after backup.

### Render and the authentication cookie

The session cookie is `HttpOnly`, `Secure` and `SameSite=Strict`, and that is never relaxed. Browsers treat each `*.onrender.com` subdomain as a different site, so a frontend on `sg-insight-frontend.onrender.com` cannot send the cookie to `sg-insight-backend.onrender.com` and login would silently fail. The supported design is **custom domains on one registrable domain**, for example `app.example.com` (static frontend, `VITE_API_URL=https://api.example.com`) and `api.example.com` (backend, `CORS_ORIGINS=https://app.example.com`). Those are same-site, so Strict cookies work with exact-origin CORS. `render.yaml` leaves both values for you to set (`sync: false`), and the backend refuses to start in production if `CORS_ORIGINS` is an `onrender.com` URL. A same-origin `/api` proxy is also valid but must be verified on your hosting before setting `SG_INSIGHT_ALLOW_ONRENDER_ORIGIN=true`. This has not been tested on a live Render deployment.

## API and readiness

- `GET /api/healthz` is a liveness check.
- `GET /api/readyz` checks SQLite integrity and indexed version-file presence.
- `DELETE /api/dataset/{dataset_id}` permanently deletes a dataset (versions, action log, proposals, recommendation history). It sits behind the same signed-session and origin checks as every other `/api/*` route; there is no HTTP endpoint for idle cleanup.
- `GET /api/auth/status`, `POST /api/auth/bootstrap`, `POST /api/auth/login`, and `POST /api/auth/logout` manage first-account setup and user sessions. Bootstrap succeeds only while the user table is empty.
- Other `/api/*` routes require a valid session when authentication is configured.
- Upload, AI, ML training, and report-generation endpoints have rate limits.
- `POST /api/dataset/train-model`, `POST /api/dataset/ml/predict` and `POST /api/dataset/ml/report` are the ML endpoints (see the example below).
- `POST /api/dataset/dashboard/pin` and `POST /api/dataset/explain-chart` accept `chart_type` values `histogram`, `bar_chart`, `line_chart`, `scatter_plot`, `box_plot`, `heatmap` and `pie_chart`.

### Example: train, predict and export a report

Interactive API docs are served by FastAPI at `/docs` (operator-only when login is enabled). With authentication enabled, log in first (`POST /api/auth/login`) and send the session cookie on every call (`curl -c jar -b jar ...`).

```bash
B=http://127.0.0.1:8000/api/dataset
# 1. upload -> returns dataset_id
curl -s -F file=@data.csv $B/upload
# 2. train (also caches the model for this dataset version)
curl -s -X POST $B/train-model -H 'Content-Type: application/json' -d '{
  "dataset_id":"<id>","task":"classification","target":"label",
  "features":["x1","x2"],"model_type":"random_forest","test_size":0.2}'
# 3. predict new rows (max 100; empty values are imputed; unknown columns are rejected)
curl -s -X POST $B/ml/predict -H 'Content-Type: application/json' -d '{
  "dataset_id":"<id>","rows":[{"x1":1.2,"x2":0.0}]}'
# 4. download the evaluation report (format: html or xlsx)
curl -s -X POST $B/ml/report -H 'Content-Type: application/json' -o report.xlsx -d '{
  "dataset_id":"<id>","task":"classification","target":"label",
  "features":["x1","x2"],"model_type":"random_forest","format":"xlsx"}'
```

`/ml/predict` returns 409 when no model has been trained for the dataset, or when the dataset changed (new version, undo, restore) after training; retrain and predict again. `/ml/report` re-runs the same deterministic evaluation and never modifies the dataset or the cached model. Rate limits: `train-model` and `ml/report` 5/min, `ml/predict` 30/min per client.

## Known limitations

- Accounts are operator-provisioned; public registration, roles and account recovery UI are not implemented. Run the included two-user security tests before release.
- SQLite writes are local and the in-memory session cache is process-local; horizontal scaling is unsupported.
- Pickle storage assumes a trusted, access-controlled data directory.
- Docker Compose, the Dockerfiles, Nginx, the CI workflow and Render are unverified until run on a real host (see Verification status). Live Ollama and a penetration test were not performed.
- Idle cleanup and dataset deletion are irreversible; schedule backups (`python -m app.core.backup`) before enabling cleanup.
- ML rejects unsupported target/feature data types and reports associations; it does not establish causation. Training time grows with rows (about 12 s for a random forest on 50,000 rows in the test environment).
- Trained models live in memory only (one per dataset, 20 datasets maximum), are not backed up and are lost on restart or any dataset change.
- The theme toggle is in the workbench top bar only (not on the upload screen). Real-browser coverage is Chromium only.
