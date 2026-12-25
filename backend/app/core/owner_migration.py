"""Offline, reversible hand-over of legacy workspaces to individual accounts.

    python -m app.core.owner_migration preview  --from local --to alice
    python -m app.core.owner_migration apply    --from local --to alice --plan <id> --confirm-username alice \\
                                                --confirm-backup --confirm-app-stopped
    python -m app.core.owner_migration history
    python -m app.core.owner_migration rollback --migration <id> --confirm-backup --confirm-app-stopped

Only the owner column of `sessions` and `feedback` changes. Versions, snapshots, history, pinned charts, proposals and
recommendation records are keyed by dataset id, so no file or row is moved, copied or deleted. Nothing is ever
assigned automatically. `preview` opens the database read-only.
"""
import argparse
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

from app.core import persistence
from app.core.auth import LEGACY_USER_ID
from app.core.request_identity import LOCAL_OWNER_ID

SOURCES = (LOCAL_OWNER_ID, LEGACY_USER_ID)
_AUDIT_TABLE = """CREATE TABLE IF NOT EXISTS owner_migrations (
    migration_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, source_owner TEXT NOT NULL, target_owner TEXT NOT NULL,
    target_username TEXT NOT NULL, plan_id TEXT NOT NULL, dataset_ids TEXT NOT NULL, feedback_ids TEXT NOT NULL,
    rolled_back_at TEXT)"""


class MigrationError(Exception):
    pass


def _open(write: bool = False) -> sqlite3.Connection:
    if not persistence.DB_PATH.is_file():
        raise MigrationError(f"No database at {persistence.DB_PATH}. Check SG_INSIGHT_DATA_DIR.")
    mode = "rw" if write else "ro"
    conn = sqlite3.connect(f"{persistence.DB_PATH.resolve().as_uri()}?mode={mode}", uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _missing_files(row) -> list[str]:
    """Names of version or snapshot files a dataset refers to but that are not on disk. Nothing is unpickled."""
    folder = persistence.VERSIONS_DIR / row["dataset_id"]
    names = [f"v{n}.pkl" for n in range(1, row["version_count"] + 1)]
    try:
        extra = json.loads(row["history_extra"] or "{}")
        entries = list(extra.get("redo", []))
        for branch in extra.get("archived", []):
            entries.extend(branch.get("entries", []))
        names += [str(e["file"]) for e in entries]
    except (ValueError, KeyError, TypeError, AttributeError):
        return ["unreadable history record"]
    return [n for n in names if not (folder / n).is_file()]


def _plan(conn, source: str, username: str, only: list[str] | None) -> dict:
    if source not in SOURCES:
        raise MigrationError(f"--from must be one of {SOURCES}; data owned by a real account is never moved.")
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
    if not {"owner_id", "history_extra", "content_hash"} <= columns or not _has_table(conn, "users"):
        raise MigrationError("Start this version of the app once (and create the account) before migrating.")
    user = conn.execute("SELECT user_id, username, active FROM users WHERE username_key = ?",
                        (username.strip().casefold(),)).fetchone()
    if user is None or not user["active"]:
        raise MigrationError("Target account was not found or is inactive.")

    rows = conn.execute("SELECT * FROM sessions WHERE owner_id = ? ORDER BY dataset_id", (source,)).fetchall()
    if only:
        unknown = sorted(set(only) - {r["dataset_id"] for r in rows})
        if unknown:
            raise MigrationError(f"Not owned by '{source}': {', '.join(unknown)}")
        rows = [r for r in rows if r["dataset_id"] in set(only)]
    datasets, conflicts, problems = [], [], []
    for row in rows:
        for other in conn.execute("SELECT dataset_id, filename, content_hash FROM sessions WHERE owner_id = ?",
                                  (user["user_id"],)):
            same_content = row["content_hash"] and row["content_hash"] == other["content_hash"]
            if same_content or row["filename"] == other["filename"]:
                conflicts.append({"dataset_id": row["dataset_id"], "existing": other["dataset_id"],
                                  "reason": "identical file" if same_content else "same filename"})
        missing = _missing_files(row)
        if missing:
            problems.append({"dataset_id": row["dataset_id"], "missing": missing})
        datasets.append({"dataset_id": row["dataset_id"], "filename": row["filename"],
                         "versions": row["version_count"], "pinned_charts": len(json.loads(row["pinned_charts"]))})
    # Feedback reports follow a whole-workspace move only, never a hand-picked subset of datasets.
    feedback = []
    if not only and _has_table(conn, "feedback"):
        feedback = [r["id"] for r in conn.execute("SELECT id FROM feedback WHERE owner_id = ? ORDER BY id", (source,))]
    state = json.dumps([source, user["user_id"], datasets, feedback, conflicts], sort_keys=True)
    return {"plan_id": hashlib.sha256(state.encode()).hexdigest()[:16], "source": source,
            "target_id": user["user_id"], "target": user["username"], "datasets": datasets,
            "feedback_ids": feedback, "conflicts": conflicts, "problems": problems}


def preview(source: str, username: str, only: list[str] | None = None) -> dict:
    with closing(_open()) as conn:
        return _plan(conn, source, username, only)


def _copy_database(label: str) -> str:
    target = persistence.DATA_DIR / f"sessions.db.{label}.bak"
    with closing(_open()) as conn, closing(sqlite3.connect(target)) as copy:
        conn.backup(copy)
    return str(target)


def apply(source: str, username: str, plan_id: str, confirm_username: str,
          only: list[str] | None = None, accept_conflicts: bool = False) -> dict:
    if confirm_username != username:
        raise MigrationError("--confirm-username must repeat the target username exactly.")
    migration_id = str(uuid.uuid4())
    database_copy = _copy_database(f"pre-owner-migration-{migration_id}")
    with closing(_open(write=True)) as conn:
        conn.execute("BEGIN IMMEDIATE")          # the plan is re-checked and applied under one write lock
        try:
            plan = _plan(conn, source, username, only)
            if plan["plan_id"] != plan_id:
                raise MigrationError("The data changed since that preview (or the plan id is wrong). Preview again.")
            if plan["problems"]:
                raise MigrationError("Some datasets have missing files; repair or exclude them first.")
            if plan["conflicts"] and not accept_conflicts:
                raise MigrationError("Conflicts found. Review them, then pass --accept-conflicts to keep both copies.")
            if not plan["datasets"] and not plan["feedback_ids"]:
                raise MigrationError("Nothing to migrate.")
            ids = [d["dataset_id"] for d in plan["datasets"]]
            for dataset_id in ids:
                conn.execute("UPDATE sessions SET owner_id = ? WHERE dataset_id = ? AND owner_id = ?",
                             (plan["target_id"], dataset_id, source))
            for report_id in plan["feedback_ids"]:
                conn.execute("UPDATE feedback SET owner_id = ? WHERE id = ? AND owner_id = ?",
                             (plan["target_id"], report_id, source))
            conn.execute(_AUDIT_TABLE)
            conn.execute("INSERT INTO owner_migrations VALUES (?,?,?,?,?,?,?,?,NULL)",
                         (migration_id, datetime.now(timezone.utc).isoformat(), source, plan["target_id"],
                          plan["target"], plan_id, json.dumps(ids), json.dumps(plan["feedback_ids"])))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return {"migration_id": migration_id, "datasets": len(ids), "feedback": len(plan["feedback_ids"]),
            "database_copy": database_copy}


def rollback(migration_id: str) -> dict:
    with closing(_open(write=True)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            record = None
            if _has_table(conn, "owner_migrations"):
                record = conn.execute("SELECT * FROM owner_migrations WHERE migration_id = ?", (migration_id,)).fetchone()
            if record is None or record["rolled_back_at"]:
                raise MigrationError("No such migration, or it was already rolled back.")
            restored, deleted = 0, []
            for dataset_id in json.loads(record["dataset_ids"]):
                row = conn.execute("SELECT owner_id FROM sessions WHERE dataset_id = ?", (dataset_id,)).fetchone()
                if row is None:
                    deleted.append(dataset_id)          # removed by its owner since; never resurrected
                elif row["owner_id"] != record["target_owner"]:
                    raise MigrationError(f"Dataset {dataset_id} now has a different owner; nothing was changed.")
                else:
                    conn.execute("UPDATE sessions SET owner_id = ? WHERE dataset_id = ?",
                                 (record["source_owner"], dataset_id))
                    restored += 1
            for report_id in json.loads(record["feedback_ids"]):
                conn.execute("UPDATE feedback SET owner_id = ? WHERE id = ? AND owner_id = ?",
                             (record["source_owner"], report_id, record["target_owner"]))
            conn.execute("UPDATE owner_migrations SET rolled_back_at = ? WHERE migration_id = ?",
                         (datetime.now(timezone.utc).isoformat(), migration_id))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return {"restored": restored, "deleted_since_migration": deleted}


def history() -> list[dict]:
    with closing(_open()) as conn:
        if not _has_table(conn, "owner_migrations"):
            return []
        return [dict(r) for r in conn.execute("SELECT * FROM owner_migrations ORDER BY created_at")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("preview", "apply"):
        p = sub.add_parser(name)
        p.add_argument("--from", dest="source", required=True, choices=SOURCES)
        p.add_argument("--to", dest="username", required=True)
        p.add_argument("--dataset", action="append", help="Limit to this dataset id (repeatable).")
        if name == "apply":
            p.add_argument("--plan", required=True)
            p.add_argument("--confirm-username", required=True)
            p.add_argument("--accept-conflicts", action="store_true")
    sub.add_parser("history")
    sub.add_parser("rollback").add_argument("--migration", required=True)
    for name in ("apply", "rollback"):
        sub.choices[name].add_argument("--confirm-backup", action="store_true", required=True)
        sub.choices[name].add_argument("--confirm-app-stopped", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "preview":
            result = preview(args.source, args.username, args.dataset)
        elif args.command == "apply":
            result = apply(args.source, args.username, args.plan, args.confirm_username, args.dataset,
                           args.accept_conflicts)
        elif args.command == "rollback":
            result = rollback(args.migration)
        else:
            result = history()
    except MigrationError as exc:
        print(f"Refused: {exc}")
        return 1
    print(f"Data directory: {persistence.DATA_DIR}")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
