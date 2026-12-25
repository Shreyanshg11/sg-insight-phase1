> **Historical report (audit note, 2026-12-22).** Everything below describes an earlier consolidation that used a
> Codex release as its base. Both V6 input archives carry that statement. Its test counts and "unchanged" file claims
> are NOT results for the current tree. Current lineage: `CHANGED_FILES.txt`; current status: `V6_STABILIZATION_NOTES.md`.
> The later, separately Codex-modified source was never supplied and is not merged here.

# SG-Insight Consolidated Release Report (version 1.0.0)

Single project: the Codex release is the only base; selected Claude V7 improvements were re-implemented inside it. Authentication stays enabled everywhere; nothing from Claude V7's authentication-free design or free-tier Render config was used. No commit, push, deployment or deletion of existing work. Original ZIPs and the existing reports (`PHASE_A_REPORT.md`, `PHASE2_3_REPORT.md`, `SG_INSIGHT_FINAL_IMPLEMENTATION_REPORT.md`, `SG_INSIGHT_FINAL_RELEASE_GATE_REPORT.md`, `SG_INSIGHT_PRODUCTION_READINESS_REPORT.md`) are byte-identical to the Codex originals.

## Verdict
**PARTIAL.** Everything that can be verified without Docker, a browser, Ollama or a live host is implemented and passing. Docker, live Render, live Ollama, Windows and real-browser checks were NOT performed (section 6), so this is not yet a deployment-verified release.

## 1. Trusted-proxy rate limiting (priority) - done
- `backend/app/core/rate_limit.py`: `SG_INSIGHT_TRUST_PROXY` is opt-in and **off by default**. When on, `X-Real-IP` is believed only if the direct peer is listed in `SG_INSIGHT_TRUSTED_PROXIES` (addresses/CIDRs). `X-Forwarded-For`, `Forwarded` and `CF-Connecting-IP` are never believed outside the existing Render branch. A missing or malformed header from a trusted proxy falls back to the proxy's own address, never to client text.
- Startup validation (`validate_proxy_config`, called in `main.py`): trust without a trusted list, an invalid entry, or `0.0.0.0/0` / `::/0` stops the app from starting.
- `frontend/nginx.conf`: overwrites `X-Real-IP` and `X-Forwarded-For` with `$remote_addr` (the append-style directive is removed) and blanks `Forwarded`, `True-Client-IP`, `CF-Connecting-IP`.
- `docker-compose.yml`: dedicated network `172.28.0.0/24`; nginx pinned to `172.28.0.10`; the backend trusts exactly that address; backend uses `expose` only (no published port, so unreachable from the host or public networks). Compose enables trust explicitly because its topology guarantees nginx is the only client; the code default stays off.
- Tests (19): off by default; trusted peer header used (IPv4/IPv6/CIDR); untrusted peer cannot spoof (same-subnet non-trusted too); X-Forwarded-For never believed; malformed headers; unsafe config rejected at startup (real subprocess); login limit per real client (client A throttled, client B not); rotating spoofed headers cannot evade the limit; an attacker cannot lock out a victim's IP; nginx and compose static checks.
- Test-order finding (not an app defect): `tests/test_auth.py` reloads `app.core.auth`, which registers the login limit again, so later tests saw requests counted twice. My new fixture keeps one entry so the tests match production. `test_auth.py` was not modified.

## 2. Final security review
| Area | Result |
|---|---|
| Auth on every protected operation | Test enumerates every method and path from the OpenAPI schema (40+ routes incl. `DELETE /api/dataset/{id}`, exports, reports, ML) and requires 401 anonymously; forged/malformed cookies rejected on reads and deletes. No HTTP route exists for cleanup |
| Persistent logout / backup-restore | Tested with a separate Python process after restart; restored backup still rejects the logged-out session; cleanup never touches or un-revokes revoked sessions |
| Origin, cookies, CORS | Forged Origin on DELETE gets 403; `DELETE` allowed by CORS only for configured origins; cookie `HttpOnly`/`Secure`/`SameSite=Strict` asserted |
| Upload limits, filenames, archive traversal | Covered by existing Codex tests (`test_upload_security`, `test_backup` incl. traversal), all passing |
| Safe errors | Catch-all returns `{"detail": "Internal server error."}`; real error logged only |
| Headers, production secrets | Headers verified. Production startup tested in subprocesses: missing auth config, secret under 32 bytes, wildcard / trailing-slash / http CORS origins all refuse to boot. New: production removes `/docs`, `/redoc`, `/openapi.json` (a typo in my route list was caught and fixed) |
| Isolation | Deleting dataset A leaves dataset B's files, session row and ancillary rows intact; traversal-style ids (`..`, `%2e%2e`, `/etc`, SQL text, etc.) delete nothing; storage layer rejects them |
| Cleanup off by default | `_purge_loop` tested: unset, `0`, negative, non-numeric values never call purge; only explicit positive values do; Dockerfile, compose and Render ship with it disabled; 1-hour floor retained |

## 3. ML and data integrity (Codex pipeline)
Preserved and tested: categorical target-leakage refusal, cross-validation, imbalance and small-holdout warnings, identifier warnings. New integrity tests (7): held-out rows disjoint from training with no rows lost; **the model never sees held-out targets** (target values of every held-out row changed by +1000, retrain, predictions unchanged); cross-validation uses only training rows; deterministic repeat runs; reported accuracy and confusion matrix match an independent recomputation from the returned predictions; legitimate features (unique integers, categorical) are never silently discarded; leakage/identifier protection still active. Codex has no ML export format beyond the API response, which carries the computed values; report generation is covered by existing tests.

## 4. Deployment and configuration
- Render blueprint test: production mode, secure cookie, `CORS_ORIGINS` and `VITE_API_URL` left to the operator (`sync: false`, custom domains on one registrable domain), no `onrender.com` origin in the file, paid plan with persistent disk, auth hash not stored in the file, signing secret generated, health check `/api/readyz`, no cleanup/proxy/AI-provider variables. The backend refuses `onrender.com` CORS origins unless explicitly overridden.
- Compose: health check, persistent named volume, memory/CPU limits, non-root container, private backend.
- Python: the pinned set requires Python 3.12+ (checked from package metadata: 3.10 and 3.11 blocked). README previously claimed 3.10-3.13; corrected to 3.12 verified, 3.13+ untested. Dockerfile stays on 3.12.
- README: added trusted-proxy section and variables, Python statement, removed unverifiable "free, never spins down" claim from `frontend/Dockerfile`.

## 5. Verification results (actually run)
| Check | Result |
|---|---|
| Backend full suite | **1051 passed** (Codex baseline 968 + 83 new: 19 proxy, 24 security review, 17 lifecycle/auth, 16 ML integration, 7 ML integrity) |
| G1/G2 + Copilot engine | 95 passed, files byte-identical |
| Focused security set (proxy, review, lifecycle, auth, backup, upload, rate limit) | 89 passed |
| Frontend lint | 0 errors, 6 warnings (same as original) |
| Frontend unit tests | 13/13 |
| Frontend build | OK |
| Frontend e2e (live backend + jsdom) | ALL UI CHECKS PASSED, 30 checks |
| Secret scan | No keys, tokens, private keys or hash literals in source; no literal credentials |
| Hygiene | No `.env`, key files, databases or pickles in the package; no nested ZIPs, caches, `node_modules`, `dist`, `backend/data` or `.git` |
| Protected files | `auth.py`, `backup.py`, Copilot engine, LLM/Ollama clients, all Codex tests and the five Codex reports unchanged; zero pre-existing test files modified |

## 6. NOT verified (blocked)
- **Docker:** not available; image builds, `docker compose up`, container health checks, the fixed nginx address / subnet and volume permissions were never run. The proxy design is tested at the code and static-config level only; nginx itself was not executed.
- **Live Render deployment** and custom-domain cookie behaviour; **Windows**; **live Ollama** (Copilot through a real model, G1/G2 end to end); **real-browser** rendering and accessibility (e2e is jsdom).
- Python: 3.12 is the supported/verified target (CI `.github/workflows/ci.yml` and both Dockerfiles use 3.12); 3.13+ is allowed by package metadata but untested. (Corrected: this line previously read "Python 3.13+ with the pins".)

## 7. Remaining risks and notes
- Deletion and idle cleanup are irreversible; keep cleanup off until backups run. Deletion is API-only (no UI button).
- Behind a second load balancer, nginx sees that balancer's address; configure nginx `real_ip` and the trusted list accordingly.
- Single operator account, single process, pickle storage (unchanged from Codex).
- The working copy still contains `SG-Insight-Completed-Tasks.zip` (a stale nested archive from the Codex release); it is excluded from the delivered ZIP and was not deleted or modified.

## 8. Changed files
Modified: `backend/app/main.py`, `core/persistence.py`, `core/session_store.py`, `core/rate_limit.py`, `engines/ml_engine.py`, `models/schemas.py`, `backend/Dockerfile`, `docker-compose.yml`, `render.yaml`, `frontend/nginx.conf`, `frontend/Dockerfile`, `.gitignore`, `README.md`, `frontend/src/main.jsx`, `frontend/src/components/ml/MLWorkspace.jsx`, `frontend/e2e/entry.jsx`, `frontend/e2e/run.mjs`.
New: `backend/app/routers/lifecycle.py`, `backend/constraints.txt`, `frontend/src/components/ErrorBoundary.jsx`, `backend/tests/test_trusted_proxy_rate_limit.py`, `test_final_security_review.py`, `test_consolidated_lifecycle_security.py`, `test_ml_leakage_cv_integration.py`, `test_ml_data_integrity.py`, this report.


---

# Addendum: History safety, Copilot accuracy and Visualization fixes

Date: 2026-12-21. This addendum records exactly what was and was not verified. Nothing below was run against real
user data; `D:\SG-Insight-UserData` was never accessed.

## Verification environment limits (honest statement)
The authoring environment had no network access, so `fastapi`, `slowapi`, `pydantic`, `httpx`, `pytest` and the frontend
toolchain (`vite`, `oxlint`) could not be installed. `slowapi>=0.1.9,<0.2` is already pinned in `backend/requirements.txt`;
the failure was an uninstalled dependency, not a repository defect. Consequently:

| Check | Result |
|---|---|
| New engine/persistence tests (unittest; version history 14, Copilot accuracy 24, visualization 21, integration 2) | PASS (61) |
| Frontend unit tests (`node --test`, 33 incl. active-dataset and chart-builder) | PASS (33) |
| Existing backend tests via a local pytest-compatible runner, original vs modified code | 412 vs 419 passed, 0 newly failing (not real pytest; 21 baseline failures/38 unimportable are missing-dependency artefacts present on the original too) |
| `tests/test_history_api.py` against the real FastAPI app | NOT VERIFIED (written, compiles, needs real dependencies) |
| Full backend pytest with real dependencies | NOT VERIFIED |
| Frontend lint (`oxlint`), production build (`vite build`), browser e2e | NOT VERIFIED |
| TypeScript check | N/A (project is JavaScript only) |
| Static inspection: compile of all Python, undefined-name scan of changed files, route/prefix/client contract cross-check, owner-isolation review | PASS |

Run `VERIFY_WINDOWS.ps1` to close every NOT VERIFIED row.

## Issue status
| # | Issue | Status |
|---|---|---|
| 1 | Restore/Undo destroyed later versions; now redo stack + archived branches, nothing deleted | PASS (engine, restart, backup); API/UI NOT VERIFIED |
| 2 | Positional comparison after deletes; now key-aligned with safe fallbacks | PASS |
| 3 | Undo button appeared dead (errors swallowed, tabs stale) | Code fixed; UI NOT VERIFIED |
| 4 | Dashboard lost after refresh / duplicate same-name sessions / wrong session | Helpers PASS; endpoints + UI NOT VERIFIED |
| 5 | version_count / log / pinned_at_version drift | PASS (loader repair, audit, fingerprint staleness); router NOT VERIFIED |
| 6 | Copilot min/max/row-level/Order_ID mapping | PASS (deterministic path + tools + tests) |
| 7 | Incorrect "unverified" warnings | PASS |
| 8 | Stale Copilot context across datasets | Prompt context PASS; workbench keyed by dataset NOT VERIFIED |
| 9 | Chart builder exposed only Pie; identifier/pie/bar suitability | Backend PASS; component NOT VERIFIED |
| 10 | Existing features preserved | No new failures vs baseline in runnable tests; e2e NOT VERIFIED |

## Regression found and fixed during review
The browser e2e (`frontend/e2e/browser-e2e.cjs`) drove the removed Pie-only builder by its old ids; its steps were
updated to the new builder (`#chart-type`, `#chart-col-0`, `[data-testid=chart-result]`). Syntax-checked only.

## Database migration
Adds nullable `sessions.history_extra` only when absent, after a one-time backup `sessions.db.pre-history-extra.bak`
(never overwritten). Old rows read as "no redo/archive". Tested with a simulated legacy schema. Backup/restore now
include `redo-*.pkl` / `arch-*.pkl` snapshots (tested round trip). Nothing is deleted by undo/restore.

## Changed files
Backend: core/persistence.py, core/session_store.py, core/backup.py, core/identifiers.py (new), core/dataset_queries.py (new),
engines/versioning_engine.py, engines/visualization_engine.py, engines/ai_engine.py, engines/copilot_engine.py,
engines/copilot_direct.py (new), routers/cleaning.py, versioning.py, visualization.py, upload.py, copilot.py, models/schemas.py.
Backend tests: test_version_history_safety.py, test_copilot_data_accuracy.py, test_visualization_correctness.py,
test_cleaning_history_integration.py, test_history_api.py (new); test_persistence.py, test_copilot_engine.py,
test_versioning_engine.py (edited).
Frontend: App.jsx, api/client.js, pages/UploadPage.jsx, pages/WorkbenchPage.jsx, components/layout/TopBar.jsx,
components/VersionHistory.jsx, components/charts/VisualizationWorkspace.jsx, components/charts/ChartBuilder.jsx (new,
replaces deleted PieChartBuilder.jsx), lib/activeDataset.js(+test), lib/chartBuilder.js(+test), e2e/browser-e2e.cjs.
Root: VERIFY_WINDOWS.ps1 (new).

## Remaining limitations
- Items marked NOT VERIFIED above.
- Redo/archive snapshots accumulate on disk by design (no automatic cleanup).
- Chart builder has no custom aggregate bar (e.g. sum of Sales by Region).
- Archived-branch recovery has an API but no UI control yet.


---

# Final corrections (verification script and Python version statements)

No application code was changed in this step.

## 1. `VERIFY_WINDOWS.ps1` hardened
| Requirement | Implementation |
|---|---|
| Stop at first failure | Each stage runs through `Invoke-Stage`; after a failure every later stage is reported `SKIPPED` and nothing else runs |
| Explicit exit-code checks | Every native call (python, pip, pytest, node, npm) goes through `Invoke-Native`, which throws unless the exit code is 0 |
| No false success | `ALL STAGES PASSED` is printed only if every stage is `PASS`; the script exits 0 only then, 1 otherwise |
| Env var preserved | The original `SG_INSIGHT_DATA_DIR` (or its absence) is saved first and restored in a `finally` block |
| Unique temp data | One directory `%TEMP%\sg-insight-verify-<guid>` holds test data and the virtual environment; removed at the end only if the name/location match, or kept with `-KeepData` |
| Never touch user data | The script aborts if the temp path would resolve inside `D:\SG-Insight-UserData`; it never reads, lists or deletes that path |
| Clear output | `PASS`/`FAIL`/`SKIPPED` per stage, timings, and a final summary table |
| Dependency pinning (new fix) | Install now uses `-c constraints.txt`, matching CI and Docker (previously unpinned) |
| Activation-policy independence (new fix) | Uses the venv's `python.exe` directly, so a restrictive PowerShell execution policy cannot block `Activate.ps1` |
| Version preflight (new) | Requires Python >= 3.12 and Node >= 22 before installing anything |

Bug found and fixed during this review: Python-launcher detection used `@($c[1])` as a splat (invalid); it now splats a variable.

## 2. Python version statements
Evidence: `numpy 2.5.x` and `scipy 1.18.x` (both pinned in `constraints.txt`) declare `Requires-Python >=3.12` (read from the
package metadata of numpy 2.5.4 / scipy 1.18.1 available in the review environment; the pinned patch releases themselves
were not downloadable offline). `pandas 3.x` and `scikit-learn 1.9.x` require >=3.11.

| Location | Before | After |
|---|---|---|
| `backend/requirements.txt` header | "All still work fine on 3.10-3.12" (wrong with the pins) | 3.12 supported/verified; 3.13+ untested; 3.10/3.11 unsupported with `constraints.txt` |
| `README.md` | 3.12, 3.13+ untested, 3.10/3.11 unsupported | Already correct; unchanged |
| This report (earlier section) | "Python 3.13+ with the pins" | 3.12 supported/verified; 3.13+ untested |
| CI / Dockerfiles | 3.12 | Unchanged (consistent) |
| Historical reports (`docs/archive/*`, `PHASE*_REPORT.md`, old checklists) | Record the Python versions used at the time (3.12/3.13/3.14) | Intentionally unchanged: they are dated records of past runs, not support statements |

## 3. PowerShell 5.1 / 7 compatibility
Statically checked only: ASCII-only file; no `&&`, `||`, `??`, `?.`, ternary or `-Parallel` in code (they appear only in a
comment); no `$IsWindows`; brackets balanced; native stderr is not redirected (avoids the 5.1 `NativeCommandError` trap).
**NOT VERIFIED by execution:** no PowerShell was available in the review environment, so the script has not been run
under 5.1 or 7. The first real run on your machine is the actual test.

## 4. Still NOT VERIFIED (unchanged)
Real-dependency API tests, full backend pytest, frontend lint, build and e2e (see the earlier addendum). Run the script.


---

# Final corrections, part 2: E2E stage in `VERIFY_WINDOWS.ps1`

No application code was changed.

## What `npm run test:e2e` actually is (inspected first)
`frontend/package.json` maps `test:e2e` to `node e2e/run-e2e.mjs`. That runner:
1. Picks a Python (env `PYTHON`, else `backend\.venv`, `.venv313`, else `py`) and requires `fastapi, pandas, sklearn, uvicorn`.
2. Installs `esbuild` and `jsdom` with `npm install --prefix <tmp>` (network) unless cached in `node_modules\.codex-e2e-deps`.
3. Creates sample data (`backend/tests/sample_data.py`), bundles the real `WorkbenchPage` (`e2e/build.mjs`), starts the backend with
   uvicorn on a free port using its own temporary `SG_INSIGHT_DATA_DIR`, and runs `e2e/run.mjs`.
4. `run.mjs` renders the page **in jsdom** against that live backend (not a real browser; no browser binary is needed) and exits 1 on any failed check.

The real-Chromium script `e2e/browser-e2e.cjs` (puppeteer-core + @sparticuz/chromium) is a separate manual flow (login-enabled
backend, preview server, `E2E_PASSWORD`). It is **not** part of `npm run test:e2e` and is not run by the script.

## Script changes
| Requirement | Implementation |
|---|---|
| E2E stage using the real setup | Final stage runs `npm run test:e2e` through `Invoke-Native` (explicit exit-code check) |
| Prerequisites | Verifies the E2E files exist, the venv imports `fastapi, pandas, sklearn, uvicorn`, and esbuild/jsdom are cached **or** the npm registry answers `npm ping` |
| NOT VERIFIED | If esbuild/jsdom are neither cached nor installable (registry unreachable) the stage is `NOT VERIFIED`, never PASS; the script then exits **2** and prints `INCOMPLETE` |
| Stop on failure | The E2E stage is last; it is skipped if any earlier stage failed, and a failure inside it exits **1** |
| Isolated data | `TEMP`/`TMP` are redirected to `<unique temp dir>\e2e-tmp` for the stage, so the harness's work dir, data dir and npm temp install stay inside the run's directory; `PYTHON` points at the run's venv |
| Restore | `SG_INSIGHT_DATA_DIR`, `PYTHON`, `TEMP`, `TMP` are saved up front and restored exactly (including "unset") in `finally` |
| Never touch user data | Unchanged guard: aborts if the temp dir would be inside `D:\SG-Insight-UserData`; that path is never read or written |
| Also | `npm.cmd` is used when present (avoids `npm.ps1` being blocked by the execution policy) |

Exit codes: **0** all stages passed; **1** a stage failed; **2** nothing failed but a stage is NOT VERIFIED.

## Verification status of this change
The script was statically linted only (ASCII, balanced brackets, no PowerShell-7-only operators in code). It has **not been executed**:
no PowerShell, npm registry access, FastAPI or browser tooling was available in the review environment. The E2E stage itself
has therefore never run. It is NOT VERIFIED until you run it.


---

# Final corrections, part 3: the 20 backend failures from the real Windows run of V4

Reported: History API 4/4 PASS; backend 1406 PASS / 20 FAIL; frontend stages skipped (script stops at first failure).
All 20 were regressions introduced by my own Copilot changes. None were pre-existing.

## Root causes
| Area (count) | Root cause | Fix |
|---|---|---|
| Copilot outlier analysis (4), outlier grounding (1), Ollama timeout / error / cut-off (4) | I answered "plain data" questions in code BEFORE calling the model. The outlier question ("...show the actual suspicious values?") matched my row-listing intent (`show`, `values`, a named column), so it returned a generic row table: no outlier analysis, and no model call to time out, fail or be cut off. My deferral list also used word stems that never match plurals (`outlier` vs "outliers"). | Removed the pre-model short-circuit entirely and the intent-guessing code with it. The model chooses the tool, as in every other Copilot path. |
| Prompt/token budget (2) | Two new tool definitions (~800 chars) plus an extra context message exceeded the small local model's context headroom (measured: 3,835 vs limit 3,646 estimated tokens; original 3,465) | The two data tools are offered only when the question is about specific values (min/max/average/total/rows/filters); schemas and context line shortened; redundant result fields removed. Re-measured: 3,485 (< 3,646). Limits unchanged. |
| Conversation-history sanitization (1) | I added a second `system` message, so the test's `sent[1:-1]` (pure history) contained a system message | Dataset context is appended to the single system prompt |
| Cloudflare tool-call history and repeated-call handling (7) | Same extra `system` message broke the required OpenAI-compatible sequence `[system, user, assistant, tool, ...]`; plain "What is the total revenue?" was also answered without the scripted tool round trip | Single system message; model-driven tool loop restored |
| Visualization API message (1) | My identifier check ran before the category-limit check, so an all-unique text column returned an "identifier" message instead of the documented "8 or fewer categories" | Category-limit message first (the API contract), with an identifier note appended; identifier protection retained |

## Design after the fix (deterministic accuracy preserved)
The model only CHOOSES `get_column_aggregate` / `get_rows`. If the turn used only those tools (plus summary/column stats) the
reply is written by code from the untruncated tool result (exact min/max with Order_ID, averages, complete rows) and checked
for grounding against those full results; the model's own wording is discarded. Outlier questions use `get_outlier_analysis`
and the existing deterministic outlier report. Tool errors fall back to the model without inventing figures.
Also: `get_rows` array schema now declares `items` (OpenAI-compatible); sensitive-data handling is unchanged (tool results pass
through the existing outbound sanitizer).

## Tests added/changed
- `test_copilot_data_accuracy.py`: rewritten to scripted-model turns (min+max exact even when the model's prose is wrong; average not flagged; complete 180-row listing; tool-error fallback; single system message with dataset context; outlier-style question reaches the model and returns the outlier report, not a row table) and renderer tests.
- `test_visualization_correctness.py`: pie message contract + identifier note.
- `test_history_api.py`: Copilot test now scripts the model (it previously relied on the removed model-free path).
- Total new/changed unittest cases runnable offline: 63.

## What was actually run for this part, and what was not
| Check | Result |
|---|---|
| New unittest modules (63 tests) | PASS (offline, stubs for `httpx`/`pydantic` only) |
| Frontend `node --test` (33) | PASS |
| Existing suite, original vs modified code, same offline shims (not real pytest) | 544 vs 551 passed; 0 newly failing; the 120 shared failures are shim limits (no TestClient/httpx) |
| `test_copilot_stability.py` engine-level tests (outlier, bounded prompts, history, timeouts/cut-off, unverified marker) against the real engine | PASS (router/TestClient and one httpx-stub test excluded: 3) |
| Worst-case prompt token estimate | 3,485 vs limit 3,646 (measured with the test's own formula) |
| **Real pytest with real dependencies (all 1,426 tests)** | **NOT RUN here (no network). Must be re-run on your machine.** |
| `test_llm_provider.py` Cloudflare tests | NOT RUN (need real `httpx`); expected fixed by reasoning above |
| Frontend lint, production build, E2E | NOT RUN here (no network). `VERIFY_WINDOWS.ps1` runs them after the backend suite passes |
| Overall | **NOT VERIFIED until `VERIFY_WINDOWS.ps1` completes with ALL STAGES PASSED** |


---

# Final corrections, part 4: `test_production_rejects_a_short_signing_secret` (subprocess timeout)

Reported on V5: 1427 passed, 1 failed - `subprocess.TimeoutExpired` (90 s) in
`tests/test_final_security_review.py::test_production_rejects_a_short_signing_secret`.

## Investigation
- `_boot()` runs `python -c "import app.main"` in a child process with production settings and waits at most 90 s. This test
  expects the import to FAIL with "at least 32 bytes".
- Startup code reviewed: no background tasks or threads are created at import (the purge and keep-warm tasks start only in the
  FastAPI lifespan); database access at import is limited to schema checks in `persistence`; the secret check is `_secret()`.
- Finding: in `app/main.py` every router was imported at the top of the module (`from app.routers import ...`), and those
  modules import pandas, scikit-learn, scipy and matplotlib (18 top-level imports). The production guards and the signing-secret
  check ran only AFTER all of that, so every rejected production start paid for the entire analytics-stack import before failing.
  This is the only startup-path property in this test that differs from the passing neighbours and that scales with machine
  speed; it was also the path that kept this security check dependent on whether the heavy stack imports quickly.
- **Not reproduced.** This review environment has no FastAPI/slowapi/pandas-ML dependencies installed and no network, so
  `import app.main` could not be run here, and I did not observe a hang. The hypothesis above (slow cold import on Windows, e.g.
  antivirus scanning freshly rewritten `.py`/`.pyc` files after the V5 update) is an inference, not a measurement.

## Fix (no timeout change, no weakened assertion)
`backend/app/main.py`:
1. The `from app.routers import ...` statement moved from the top of the module to immediately AFTER the production startup
   guards (CORS, proxy, authentication, account-store checks).
2. The signing-secret check (`_secret()`) is now also performed inside that guard block, so a short key is rejected before the
   routers load. The original later check is kept unchanged as defence in depth.
Verified statically: no module-level statement uses a router name before the new import line (first use: line 258; import:
line 213); the modules loaded before the guards (`rate_limit`, `auth`, `request_identity`, `session_store`, `persistence`,
`model_cache`) import none of sklearn/scipy/matplotlib/shap/reportlab/openpyxl at top level. Error messages are unchanged.

New regression test (`test_final_security_review.py::test_misconfigured_production_is_rejected_before_the_analytics_stack_is_imported`):
boots with a short secret and asserts the rejection message AND that `sklearn`, `scipy` and `matplotlib` are not in `sys.modules`.
`_boot()` gained an optional `_code` argument; its default behaviour is unchanged.

## Verification status
| Check | Result |
|---|---|
| `compileall` of backend app and tests | PASS |
| Pre-guard import closure contains no heavy libraries (static AST walk) | PASS |
| Router names not used before the moved import (static) | PASS |
| New unittest modules (63) | PASS (offline) |
| `test_production_rejects_a_short_signing_secret` and the full backend suite with real dependencies | **NOT RUN here; must be run on Windows** |
| New fail-fast test | **NOT RUN here** (needs real FastAPI) |

If the target test still times out after this change, the import is not the cause and the next step is measurement:
run `python -X importtime -c "import app.main" 2> importtime.txt` with the same production environment variables and report the
slowest entries (see the instructions delivered with this release).
