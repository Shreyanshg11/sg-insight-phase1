# SG-Insight V6 release notes (invite-only beta candidate, not yet verified for release)

## Lineage
Base: sg-insight-fixed-v6.zip (itself descended from an earlier Codex release, per its own report), with fixes ported
from SG-Insight-V6-Fixed-Source.zip. The newer Codex-modified source was never supplied. See CHANGED_FILES.txt.

## Moving existing data to an account
Data made without login belongs to `local` (`legacy-operator` for the old single login). Nothing moves by itself.
Run from backend/, with the same SG_INSIGHT_DATA_DIR as the app:
1. Start this version once, create the account, stop the app, back up the data directory.
2. `python -m app.core.owner_migration preview --from local --to <name>` (read-only; note the plan_id).
3. `python -m app.core.owner_migration apply --from local --to <name> --plan <plan_id> --confirm-username <name> --confirm-backup --confirm-app-stopped`
4. Start the app, sign in, check datasets, versions, history and charts.

Undo: stop the app, `python -m app.core.owner_migration rollback --migration <migration_id> --confirm-backup --confirm-app-stopped`.
Rollback returns ownership only, so later work on those datasets goes back with them.
`--dataset <id>` (repeatable) splits data between accounts; feedback reports then stay with the old owner.

## Accounts (multi-user)
1. Set ENVIRONMENT=production, CORS_ORIGINS=https://your.domain, SG_INSIGHT_SESSION_SECRET (32+ random bytes),
   SG_INSIGHT_COOKIE_SECURE=true, SG_INSIGHT_DATA_DIR=<persistent disk>.
2. Do NOT set SG_INSIGHT_AUTH_PASSWORD_HASH with individual accounts: production refuses to start.
3. Create accounts in the backend environment: `python -m app.core.user_admin create-user <name>`.
   Docker production: the backend will not start with no account and no bootstrap token, so create the first one with
   `docker compose run --rm backend python -m app.core.user_admin create-user <name>` (compose does not pass the token).
   (Outside compose, for the first account only, set SG_INSIGHT_BOOTSTRAP_TOKEN, 32+ characters.) There is no public sign-up.
4. Admin id: `python -c "from app.core import persistence as p; c=p._connect(); print([tuple(r) for r in c.execute('select user_id, username from users')])"`
   then set SG_INSIGHT_ADMIN_USER_IDS.
5. Keep SG_INSIGHT_MAX_SESSIONS=0 and SG_INSIGHT_SESSION_TTL_HOURS=0: non-zero values can delete stored datasets.
   Check your host's config for these.

## Managing accounts (run from backend/)
`python -m app.core.user_admin` + `list-users`, `set-password <name>`, `disable-user <name>`, `enable-user <name>`, `audit-log`.
A password change ends that account's sessions. Everyone must sign in once after upgrading to this version.
Disabling keeps all data.

## Other variables
AI: AI_PROVIDER, OLLAMA_MODEL, OLLAMA_API_KEY (secret), OLLAMA_TIMEOUT, OLLAMA_MAX_CONCURRENCY.
Limits: SG_INSIGHT_MAX_UPLOAD_MB, SG_INSIGHT_MAX_DATAFRAME_MB, SG_INSIGHT_MIN_FREE_DISK_MB.
Proxy: SG_INSIGHT_TRUST_PROXY, SG_INSIGHT_TRUSTED_PROXIES. One-service hosting: SG_INSIGHT_SERVE_FRONTEND.

## Database and storage
SQLite plus pickled dataset versions under SG_INSIGHT_DATA_DIR. Run one backend process.
1. Stop the app and copy the whole data directory/volume elsewhere.
2. Start the new version. It adds `sessions.content_hash` (a .bak of the database is written first) and a `feedback` table.
3. Datasets with no owner (NULL) stay hidden: `user_admin list-unowned`, then `assign-unowned <id> <name> --confirm-backup`.
4. Rollback: stop, restore the copied directory, run the old code.

## Deploy (only after the checks pass)
1. Run VERIFY_WINDOWS.ps1; fix failures. 2. `docker compose build`, then start on a test volume.
3. With two accounts, confirm neither sees the other's datasets, reports or feedback. 4. Test Copilot on your model.
5. Put behind HTTPS (SG_INSIGHT_DEPLOYMENT_GUIDE.md). Back up the data directory on a schedule.

## Open
Report/ML settings persistence, unsaved-change warnings, background jobs, external error monitoring,
self-service sign-up and password reset (operator commands only).

## Backup and restore commands (run from backend/, app stopped)
`python -m app.core.backup create <new-file.zip>` and `python -m app.core.backup restore <file.zip> <empty-dir>`.
Restore only archives you made: dataset versions are pickle files, so a crafted archive could run code.
