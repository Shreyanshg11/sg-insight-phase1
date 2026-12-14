# SG-Insight v1.1.0 Release Candidate — Verification Report

Status vocabulary: **PASS** (executed, evidence below) · **FAIL** · **BLOCKED** (could not be run; reason given) · **NOT TESTED**.
Environment: Linux sandbox, Python 3.12, Node 22, headless Chromium (`@sparticuz/chromium` via `puppeteer-core`). Baseline: v1.0.0 (`SG-Insight-Final-Release.zip`, SHA-256 `1af0933a…a8e2c8`, left unchanged).
Not available: Docker, Nginx, GitHub repository access, Render, Firefox/Safari.

## 1. Release readiness verdict

**Release candidate: application code is verified; deployment is NOT verified. This build is NOT declared production-ready.**
Backend, frontend and real-browser (Chromium) checks pass. Docker Compose, the Dockerfiles, Nginx proxying, GitHub Actions and Render were not executed (BLOCKED), so no deployment claim is made. Before production: run `DEPLOYMENT_RUNBOOK.md` on a Docker host and on Render, run the CI workflow, and commission an independent security review.

## 2. Test results (run inside the packaged release copy)

| Check | Result | Detail |
|---|---|---|
| Backend `pytest` | PASS | 1126 passed, 0 failed (v1.0.0: 1086; +40 new tests) |
| Frontend unit tests (`npm test`) | PASS | 20 passed |
| Lint (`oxlint`) | PASS | 0 errors, 7 warnings (same 7 as v1.0.0) |
| Production build (`vite build`) | PASS | |
| jsdom UI check (`npm run test:e2e`) | PASS | "ALL UI CHECKS PASSED" (jsdom is not a real browser) |
| Real-browser E2E (headless Chromium, `frontend/e2e/browser-e2e.cjs`) | PASS | 18/18 steps, 0 page errors; real backend with login on + built frontend served by `vite preview` |
| Backup / restore CLI on live data | PASS | archive created while server data existed; restored to a new directory; all 3 restored datasets served (320 rows each); restore into a non-empty directory refused |
| Live backend start, `/api/readyz`, `/api/healthz` | PASS | uvicorn without containers |

Browser steps covered (all PASS): wrong then correct login · upload via UI · profile render · apply duplicate-removal cleaning (v1→v2) · EDA tab · Visualization tab and pie builder lists only ≤8-category columns (`seg, flag, label`; excludes 320-unique `uid`) · pie create (3 slices), explain, pin · dashboard shows pinned pie · ML train with a boolean feature · prediction form offers false/true and predicts · HTML and XLSX report downloads through the UI (`ml_evaluation_report.html` 4,050 B, `.xlsx` 8,929 B; MIME `text/html` and `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`; content verified) · stale-model message after the dataset changes · theme toggle recolours charts (pie `rgb(37,99,235)`→`rgb(79,142,247)`, background `rgb(246,247,249)`→`rgb(15,18,22)`), no dark-only grid colours in light theme (29 SVG elements checked), explicit choice survives refresh, fresh profile follows OS and stores nothing · logout locks the API (401).
Not covered by the browser run: report-download **error** path in the UI (only API-level 4xx tests), mobile layout, Firefox/Safari, accessibility audit (all NOT TESTED).

## 3. Requested improvements

| # | Item | Status | Notes |
|---|---|---|---|
| 1 | Pie chart UI | PASS | "Create a pie chart" builder on the Visualization tab (`PieChartBuilder.jsx`) + read-only `POST /api/dataset/chart-preview`; explain and pin work; 8-category limit enforced by the backend (400) and mirrored in the column list. Added `explain_chart` pie branch earlier in this series. |
| 2 | Theme-aware charts | PASS | All hard-coded chart colours replaced by CSS variables (grid, axes, line, scatter, box, heatmap/correlation fills, pie palette with light/dark variants). Verified in Chromium. Also fixed: merely visiting the app saved the OS theme as an explicit choice. Light-theme screenshot inspected visually. |
| 3 | Boolean ML features | PASS | bool, nullable `boolean` and object True/False(+blank) columns encoded as `"true"/"false"` for training and prediction; accepted inputs `true/false/1/0` (any case, bool); anything else → clear 400. Boolean columns now offered as feature candidates. Tests: bool, blanks, mixed, invalid, regression, API round trip. |
| 4 | Model lifecycle | PASS | Stale-model protection by version number **and** data identity (weak reference). Found and fixed: after undo + a different edit, the reused version number let a model trained on discarded data serve predictions. Tests: cleaning via API, undo+edit, delete, purge, eviction bound (20), retraining, report reuse rules. Models stay in memory only; documented. |
| 5 | Report downloads | PASS | Real-browser download of HTML and XLSX with filenames, MIME, content and auth (cookie) verified; 401 without login; API error handling tested. Through **Nginx**: BLOCKED. |

## 4. Security and reliability audit

Method: code review of auth, upload, persistence, export and report paths; automated probes; regression tests (`test_security_audit_v11.py`, `test_edge_cases_v11.py`, extras in `test_auth.py`). **Not a penetration test; no certification claimed.**

| Severity | Finding | Status |
|---|---|---|
| High | Stored XSS in the downloadable **HTML analysis report**: column names/values were interpolated unescaped (`<img onerror>` / `<script>` survived) | FIXED (all dataset-derived text escaped; legitimate `&` stays readable) + tests |
| Medium | PDF report built ReportLab paragraphs from unescaped column lists (`<img src=file://…>` raised an error → report failed; markup injection into PDF text) | FIXED + tests (pdf, markdown, notebook formats survive hostile input) |
| Medium | CSV/XLSX formula injection: exports and ML XLSX reports wrote user text such as `=HYPERLINK(...)` as live formulas | FIXED (`core/export_safety.py`; numbers and phone-like text untouched) + tests (no formula cells) |
| Medium | `/docs`, `/redoc`, `/openapi.json` reachable without login when login is enabled (full API map) | FIXED (operator-only) + test |
| Low | OS-derived theme stored as a user choice on first visit | FIXED |
| Info | Every OpenAPI path requires login except `/api/auth/status`, `/api/auth/login`, `/api/healthz`, `/api/readyz` (and `/`) | PASS — enforced by an enumerating test |
| Info | Hostile dataset ids (`../`, encoded traversal, NUL, 300 chars, SQL text) → 4xx, never 5xx; upload filename never used as a path or in Content-Disposition | PASS |
| Info | Hostile uploads (renamed binary, empty, `.txt`, fake xlsx/xls) → 4xx; 26 MB CSV → 413 | PASS |
| Info | Evil `Origin`: no CORS grant; state-changing request with valid cookie → 403 | PASS |
| Info | Security headers (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store`) on API responses | PASS |
| Info | Login: scrypt hash, signed HttpOnly cookie, rate limiting, logout revocation (existing tests all pass) | PASS |
| Info | SQL: values are parameterised; the two f-string statements interpolate only fixed table/column names; no secret/cookie/password values in log statements (static grep) | PASS (static review only) |
| Accepted risk | Version files are pickles read from the data directory (documented; acceptable only for a trusted, access-controlled directory) | OPEN — documented, not changed |
| Not done | Penetration test, dependency CVE audit, TLS/HSTS verification (TLS is terminated outside the app), secrets-scanning of history | NOT TESTED |

## 5. Regression coverage

Dataset upload, profiling, cleaning, versions/undo, EDA, visualizations, Copilot, recommendations, ML, reports, auth, backup/restore and theme are covered by the 1126 backend tests, 20 frontend tests, the jsdom check and the 18 browser steps above. New edge-case tests: empty/header-only/degenerate files, tiny/constant/all-missing ML inputs, pie edge cases (single category, numeric codes, all-missing), wide (150 columns) and long (120,000 rows) inputs → no 5xx.
Limits of the above: backup/restore has no UI (CLI only); Copilot was exercised by the existing suite and the Copilot panel rendering in the browser, **not** against a live Ollama model (NOT TESTED).

## 6. Performance (50,000 rows × 7 columns, 3.6 MB CSV, in-process)

| Operation | Time |
|---|---|
| Upload / profile / chart recommendations / EDA overview / pie preview | 0.15 s / 0.10 s / 0.15 s / 0.04 s / 0.01 s |
| Train random forest (CV + importance) | 11.8 s |
| Predict 100 rows | 0.03 s |
| ML report HTML / XLSX (before change) | 12.1 s / 13.0 s (retrained every time) |
| Analysis report (HTML), dataset XLSX export | 1.0 s / 4.3 s |

Fix applied: ML reports now reuse the cached evaluation when settings and data are unchanged (training is deterministic), removing the 12 s retrain; otherwise behaviour is unchanged. Training itself (11.8 s at 50k rows) was left as is. Not measured: concurrent load, 1M-row files, browser rendering of very large charts.

## 7. Deployment verification

| Item | Status | Reason / evidence |
|---|---|---|
| Docker build backend/frontend | BLOCKED | no Docker in the environment |
| `docker compose up`, container health, volume persistence | BLOCKED | same |
| Nginx reverse proxy, report downloads through Nginx | BLOCKED | no Nginx; `nginx.conf` only read (not a test) |
| `/api/healthz`, `/api/readyz` | PASS (uvicorn, no container) | 200 |
| Frontend serving + API connectivity | PASS (`vite preview` + CORS, no Nginx) | browser E2E |
| Environment variables | PASS (code) / BLOCKED (containers) | startup refusal rules covered by existing tests; compose/render env not executed |
| GitHub Actions workflow | BLOCKED | no repository access; YAML parsed only, never run |
| Render blueprint and instructions | NOT TESTED | `DEPLOYMENT_RUNBOOK.md` is a checklist, unexecuted |
| Persistent storage | PASS (local data dir, backup/restore) / BLOCKED (volume/disk) | |

## 8. Known limitations and unresolved blockers

- All deployment items marked BLOCKED/NOT TESTED above (Docker, Nginx, CI run, Render).
- Single-operator, single-instance; process-local cache; pickle storage trusted-directory only.
- Models are in memory only and lost on restart; not in backups.
- Training time scales with rows (about 12 s at 50,000 rows).
- Theme toggle exists only in the workbench top bar; browser coverage is Chromium only; no accessibility audit; no live Ollama test.
- The real-browser script is not wired into CI (to avoid adding dependencies); run it manually per README.

## 9. Files changed since v1.0.0

Added (6):
- backend/app/core/export_safety.py
- backend/tests/test_edge_cases_v11.py
- backend/tests/test_security_audit_v11.py
- frontend/e2e/browser-e2e.cjs
- frontend/src/components/charts/PieChartBuilder.jsx
- Only in v1.1.0/DEPLOYMENT_RUNBOOK.md

Modified (30):
- README.md
- SG_INSIGHT_DEPLOYMENT_GUIDE.md
- SG_INSIGHT_KNOWN_LIMITATIONS.md
- VERSION
- backend/app/core/model_cache.py
- backend/app/engines/ml_engine.py
- backend/app/engines/ml_report.py
- backend/app/engines/report_engine.py
- backend/app/main.py
- backend/app/routers/analysis.py
- backend/app/routers/ml.py
- backend/app/routers/versioning.py
- backend/app/routers/visualization.py
- backend/tests/test_ml_predict.py
- backend/tests/test_visualization_engine.py
- frontend/src/api/client.js
- frontend/src/components/charts/BoxPlotView.jsx
- frontend/src/components/charts/ChartRecommendationCard.jsx
- frontend/src/components/charts/HeatmapView.jsx
- frontend/src/components/charts/LineChartView.jsx
- frontend/src/components/charts/PieChartView.jsx
- frontend/src/components/charts/ScatterPlotView.jsx
- frontend/src/components/charts/VisualizationWorkspace.jsx
- frontend/src/components/eda/EDACorrelation.jsx
- frontend/src/components/eda/EDARelationships.jsx
- frontend/src/components/layout/ThemeToggle.jsx
- frontend/src/index.css
- frontend/src/lib/theme.js
- frontend/src/lib/theme.test.js
- frontend/src/main.jsx

Regenerated: docs/archive/RELEASE_MANIFEST.md. Not modified: Dockerfiles, docker-compose.yml, render.yaml, nginx.conf, CI workflow, requirements/constraints.
