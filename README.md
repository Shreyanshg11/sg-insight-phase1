# SG-Insight

> **Version 1.1.0 (release candidate).** Single-operator workbench with signed sessions, supervised ML (including boolean features, prediction and reports), a pie chart builder, a theme-aware light/dark UI, security hardening from the v1.1 audit, and CI. **Docker, Nginx and GitHub Actions deployment are NOT verified** (see [Verification status](#verification-status)); this is not declared production-ready. Historical `SG_INSIGHT_*_REPORT.md`, `PHASE_*` and checklist files are point-in-time records from earlier phases and are superseded by this README and `VERIFICATION_REPORT_v1.1.0.md`.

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
- **Operations:** optional single-operator login, per-client rate limits, backup/restore CLI, readiness probes, opt-in idle-dataset cleanup.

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

The backend defaults to `OLLAMA_BASE_URL=http://localhost:11434`, `OLLAMA_MODEL=qwen2.5:3b`, and `OLLAMA_TIMEOUT=180`. Set these environment variables before starting the backend to use another local/private Ollama endpoint or model. SG-Insight supports Ollama only. A removed/unsupported `AI_PROVIDER` value fails clearly; there is no external or paid fallback.

If Ollama is stopped or the model is missing, `/api/ai/status` reports the state and AI features return an actionable error. Deterministic analysis and exports remain available.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local or privately reachable Ollama service. |
| `OLLAMA_MODEL` | `qwen2.5:3b` | Installed Ollama model tag. |
| `OLLAMA_TIMEOUT` | `180` | Maximum Ollama request duration in seconds. |
| `SG_INSIGHT_DATA_DIR` | `backend/data` | Persistent SQLite and version-file directory. |
| `CORS_ORIGINS` | Local Vite ports | Comma-separated exact frontend origins; never use `*` with credentials. |
| `ENVIRONMENT` | unset | Set to `production` to require authentication and production cookie settings. |
| `SG_INSIGHT_AUTH_PASSWORD_HASH` | unset | Scrypt hash for the single operator password. Never store the raw password here. |
| `SG_INSIGHT_SESSION_SECRET` | unset | At least 32 random bytes used to sign expiring session cookies. |
| `SG_INSIGHT_COOKIE_SECURE` | inferred | Set `true` behind HTTPS. Production and Render always require Secure cookies. |
| `SG_INSIGHT_RATE_LIMIT_ENABLED` | `true` | Disable only in isolated automated tests. |
| `VITE_API_URL` | `http://localhost:8000` | Frontend API origin, inlined at build time. Use empty for same-origin reverse proxy. |
| `SG_INSIGHT_SESSION_TTL_HOURS` | `0` (off) | Opt-in: delete datasets idle longer than this many hours (minimum effective value 1). Authentication/revocation data is never touched. **Take a backup before enabling.** |
| `SG_INSIGHT_MAX_SESSIONS` | `0` (off) | Opt-in cap on stored datasets; least recently used are removed first, never one used in the last hour. |
| `SG_INSIGHT_ALLOW_ONRENDER_ORIGIN` | unset | Only set after verifying a same-origin `/api` route. Otherwise production refuses an `*.onrender.com` CORS origin (see Deployment). |
| `SG_INSIGHT_TRUST_PROXY` | unset (off) | Opt-in. When true, the client IP for rate limits is read from `X-Real-IP`, but only for requests whose direct peer is listed in `SG_INSIGHT_TRUSTED_PROXIES`. Never enable it when the backend port is reachable by untrusted clients. |
| `SG_INSIGHT_TRUSTED_PROXIES` | unset | Comma-separated addresses/CIDRs of your reverse proxy (required with `SG_INSIGHT_TRUST_PROXY`; `0.0.0.0/0` is refused at startup). |
| `LOG_LEVEL` | `INFO` | Python logging level. Unhandled errors are logged server-side and returned to clients as a generic JSON 500. |
| `AI_PROVIDER` | `ollama` | Only `ollama` is supported; any other value is rejected. |
| `SG_INSIGHT_LOG_LEVEL` | `INFO` | Log level for the `sg_insight` logger. |
| `SG_INSIGHT_PROPOSAL_TTL_SECONDS` | `1800` | Lifetime of unconfirmed Copilot proposals. |
| `SG_INSIGHT_MAX_SESSION_MEMORY_MB` | `768` | Per-dataset in-memory size limit across versions. |
| `SG_INSIGHT_MIN_FREE_DISK_MB` | `100` | Writes are refused below this much free disk. |
| `RENDER` | unset | Set automatically by Render; forces production behaviour (auth, Secure cookies, rate-limit proxy handling). |

### Single-operator authentication

Authentication is optional only for local loopback development. Production and Render startup fail unless both the password hash and signing secret are configured. There is no public registration or multi-user account system; all authenticated operators share one workspace. Do not expose the unauthenticated local-development configuration to a network.

Create a password hash interactively (the password is not echoed):

```powershell
cd backend
python -m app.core.auth --hash-password
```

Set the printed `scrypt$...` value as `SG_INSIGHT_AUTH_PASSWORD_HASH`. Generate a separate random signing key and store it as a secret environment variable, for example with Python:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set `ENVIRONMENT=production`, `SG_INSIGHT_COOKIE_SECURE=true`, and exact `CORS_ORIGINS` values for a hosted service. Cookies are HttpOnly, SameSite Strict, and expire after eight hours. Login is rate limited. This protects the single operator workspace; multi-user data ownership and isolation are not implemented.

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

Single process, single operator: datasets live in memory per process and are persisted to SQLite plus pickle version files under `SG_INSIGHT_DATA_DIR`.

## ML model lifecycle

- Training (`POST /api/dataset/train-model`) fits on a training split, evaluates on a held-out split and caches **one model per dataset in memory** (20 datasets maximum, least recently used evicted).
- A cached model is valid only for the exact dataset version it was trained on, tracked by version number **and** the data object, because version numbers are reused after undo. Cleaning, undo, restore or deletion makes it stale: `/ml/predict` answers 409 "Retrain before predicting".
- Deleting or purging a dataset evicts its model. Models are **never written to disk** (no pickled model files) and are lost on restart; they are not in backups. Retrain after a restart.
- `/ml/report` reuses the cached evaluation only for identical settings and unchanged data; otherwise it re-runs the same deterministic evaluation. Reports never modify data or the cached model.

## Security notes

- **Authentication:** optional single-operator login (scrypt hash, signed HttpOnly SameSite=Strict cookie, server-side logout revocation). When login is enabled every `/api/*` route except `/api/auth/status`, `/api/auth/login`, `/api/healthz` and `/api/readyz` requires a session, and so do `/docs`, `/redoc` and `/openapi.json`. A test enumerates the OpenAPI paths to enforce this.
- **Origin check:** state-changing requests from a non-allowed `Origin` are rejected (403) when login is enabled; CORS grants only `CORS_ORIGINS`.
- **Exports:** CSV/XLSX exports and ML XLSX reports neutralise spreadsheet formula injection (text starting with `=`, `@`, or `+`/`-` followed by non-numeric text is prefixed with a quote). HTML reports escape all dataset-derived text; PDF report text is escaped for ReportLab.
- **Input handling:** dataset ids must be UUIDs (no path or SQL use of raw ids), uploads are type/size/row/column limited, request bodies are capped, and 5xx responses are generic.
- **Storage trust:** version files are pickles and are only ever read from the data directory the app wrote. Restrict filesystem access to that directory; do not deploy it multi-tenant without replacing pickle with a safe format.
- **Secrets:** never commit `.env`; set `SG_INSIGHT_AUTH_PASSWORD_HASH` and `SG_INSIGHT_SESSION_SECRET` (>= 32 bytes) via your host's secret store. Back up the data directory before enabling idle cleanup.
- This is a code-level review with regression tests. **No penetration test or external security audit has been performed**, and no certification is claimed.

## Tests and quality checks

```powershell
cd backend
python -m pytest -q          # 1126 tests at v1.1.0
cd ..\frontend
npm test                     # 20 Node unit tests (theme, AI status, recommendation state)
npm run lint                 # oxlint: 0 errors (7 pre-existing warnings)
npm run build                # production bundle
npm run test:e2e             # jsdom UI check against a live local backend (not a real browser)
```

The shell wrapper behind `test:e2e` is intended for Git Bash/WSL.

### Real-browser E2E (headless Chromium)

`frontend/e2e/browser-e2e.cjs` drives the real built app in headless Chromium: login (wrong then correct password), upload, cleaning, EDA, pie chart create/explain/pin, dashboard, ML train and predict with a boolean feature, HTML and XLSX report downloads (filename, MIME, content), stale-model message, light/dark toggle and refresh persistence, and logout. It is deliberately outside `npm test` and CI so the project gains no new dependency; its header lists the exact setup (`puppeteer-core` + `@sparticuz/chromium` installed in a scratch directory, backend with login enabled, frontend built with `VITE_API_URL` and served by `vite preview`).

`.github/workflows/ci.yml` runs the backend tests, frontend lint/test/build/e2e and `docker compose build` on every push and pull request. It has not yet been executed on GitHub.

## Verification status

Evidence for each line is in `VERIFICATION_REPORT_v1.1.0.md`.

| Item | Status |
|---|---|
| Backend tests, frontend unit tests, lint, production build, jsdom e2e | PASS (Linux, Python 3.12, Node 22) |
| Real-browser E2E in headless Chromium (login, upload, clean, charts incl. pie, ML, report downloads, theme, logout) | PASS 18/18 against a local backend and `vite preview` |
| Live backend start, `/api/readyz`, backup/restore CLI round trip | PASS |
| `docker compose build/up`, Dockerfiles, `nginx.conf`, report downloads through Nginx | **BLOCKED** (no Docker or Nginx in the test environment) |
| GitHub Actions workflow run | **BLOCKED** (no repository access) |
| Render deployment | **NOT TESTED** (instructions in `DEPLOYMENT_RUNBOOK.md` are unexecuted) |
| Firefox/Safari, mobile, accessibility audit, load testing, penetration test | NOT TESTED |

## Deployment

`render.yaml` is a deployment template, not a deployment record. It requires operator-supplied password hash, exact frontend CORS origin, and secret signing key. It attaches a persistent disk to the single backend instance. Render does not provide an Ollama service in this template; AI features remain unavailable there until a trusted private Ollama endpoint is configured. No paid API fallback exists. Do not set an Ollama URL to a public unauthenticated endpoint.

Before deployment, configure HTTPS, secrets, persistent disk capacity, a reachable private Ollama service if needed, backups, monitoring, and a restore drill. The app currently has no multi-user accounts, per-user ownership, distributed session store, or multi-worker-safe dataset cache. The free/ephemeral hosting plan is not suitable for persistent user datasets. This project has not been deployed or penetration tested.

### Render and the authentication cookie

The session cookie is `HttpOnly`, `Secure` and `SameSite=Strict`, and that is never relaxed. Browsers treat each `*.onrender.com` subdomain as a different site, so a frontend on `sg-insight-frontend.onrender.com` cannot send the cookie to `sg-insight-backend.onrender.com` and login would silently fail. The supported design is **custom domains on one registrable domain**, for example `app.example.com` (static frontend, `VITE_API_URL=https://api.example.com`) and `api.example.com` (backend, `CORS_ORIGINS=https://app.example.com`). Those are same-site, so Strict cookies work with exact-origin CORS. `render.yaml` leaves both values for you to set (`sync: false`), and the backend refuses to start in production if `CORS_ORIGINS` is an `onrender.com` URL. A same-origin `/api` proxy is also valid but must be verified on your hosting before setting `SG_INSIGHT_ALLOW_ONRENDER_ORIGIN=true`. This has not been tested on a live Render deployment.

## API and readiness

- `GET /api/healthz` is a liveness check.
- `GET /api/readyz` checks SQLite integrity and indexed version-file presence.
- `DELETE /api/dataset/{dataset_id}` permanently deletes a dataset (versions, action log, proposals, recommendation history). It sits behind the same signed-session and origin checks as every other `/api/*` route; there is no HTTP endpoint for idle cleanup.
- `GET /api/auth/status`, `POST /api/auth/login`, and `POST /api/auth/logout` manage the optional single-operator session.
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

- Authentication is single-operator only; no user table, role system, or per-user datasets exist.
- SQLite writes are local and the in-memory session cache is process-local; horizontal scaling is unsupported.
- Pickle storage assumes a trusted, access-controlled data directory.
- Docker Compose, the Dockerfiles, Nginx, the CI workflow and Render are unverified until run on a real host (see Verification status). Live Ollama and a penetration test were not performed.
- Idle cleanup and dataset deletion are irreversible; schedule backups (`python -m app.core.backup`) before enabling cleanup.
- ML rejects unsupported target/feature data types and reports associations; it does not establish causation. Training time grows with rows (about 12 s for a random forest on 50,000 rows in the test environment).
- Trained models live in memory only (one per dataset, 20 datasets maximum), are not backed up and are lost on restart or any dataset change.
- The theme toggle is in the workbench top bar only (not on the upload screen). Real-browser coverage is Chromium only.
