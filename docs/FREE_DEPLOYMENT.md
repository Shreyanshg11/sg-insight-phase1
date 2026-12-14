# Hosting constraints and safe deployment notes

This document replaces the historical free-demo instructions. **Do not deploy the current multi-user application on ephemeral free storage with real datasets.** The SQLite account/session metadata and version files must persist together, and the project requires a single backend instance. A service restart on ephemeral storage can lose data and invalidate account/session state.

## Required architecture

- Select a hosting plan that supports a durable disk mounted at `SG_INSIGHT_DATA_DIR` (for example `/app/data`). Confirm backup and restore separately; a disk is not a backup.
- Keep one backend instance/worker. The in-memory dataset and model caches are not shared across processes.
- Use a frontend and API on compatible custom domains under one registrable domain so the `SameSite=Strict` cookie works. Configure exact `CORS_ORIGINS`; do not relax cookie policy to compensate for incompatible domains.
- Configure `ENVIRONMENT=production`, a strong `SG_INSIGHT_SESSION_SECRET`, and HTTPS. Public demo mode is disabled for production.
- Provision the first account through the one-time bootstrap token; remove the token after setup. Provision later accounts with the backend operator CLI. There is no public registration flow.
- Keep legacy datasets quarantined until an operator reviews ownership and explicitly maps each dataset after creating a backup.

## AI provider options

Ollama is the default and can be self-hosted, but the SG-Insight backend needs private network reachability to it. Do not expose an unauthenticated Ollama endpoint publicly. Cloudflare Workers AI is optional, not an automatic fallback. Its adapter removes raw sample rows and common PII patterns, but aggregate outputs and business facts may remain sensitive. Review provider terms, redaction configuration, model availability, pricing and account limits before sending data externally. No provider inference was live-tested for this implementation. `SG_INSIGHT_AI_BUDGET_REQUESTS` is only an in memory safety limit; it resets on every restart and is **not** a durable or exact billing control.

## Release checks

Before release, run the complete backend suite, frontend unit tests, lint and production build on supported tool versions. On a Docker host, build the actual configured images, start Compose, verify health/readiness and `/api` proxying, then prove data and revocation persistence across restart using temporary data. In staging, verify custom-domain login/logout, account isolation, CORS, backup/restore and AI connectivity.

The current task environment could not access the npm registry and had no usable backend pytest environment; Docker and live hosting were unavailable. Consult `SG_INSIGHT_DEPLOYMENT_GUIDE.md` for the exact verification status. No production deployment is claimed.
