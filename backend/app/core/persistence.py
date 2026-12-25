"""
Disk-backed persistence for dataset sessions.

`SessionStore` (in session_store.py) still keeps everything in an in-memory
dict for the hot path — every request reads/writes a plain DatasetSession
object with no serialization overhead. This module is the write-through /
read-through layer underneath it, so restarting the backend process doesn't
lose datasets:

- Session metadata (filename, investigation goal, pinned charts) and the
  full action log live in a small SQLite database — structured and cheap to
  rewrite on every mutation.
- Each dataset VERSION's actual DataFrame is stored as its own pickle file
  on disk (`versions/<dataset_id>/v<N>.pkl`) rather than as a SQLite BLOB.
  That keeps the DB itself small regardless of how large the datasets are,
  and means undo/restore can free a version's storage immediately (delete
  its file) instead of leaving dead rows behind.

Security note: pickle can execute arbitrary code on load. That's safe here
ONLY because this backend ever unpickles files it wrote itself — never a
user-supplied pickle (uploads go through pandas' CSV/Excel readers, never
straight to pickle.load). If this ever becomes a shared/multi-tenant
deployment, swap `to_pickle`/`read_pickle` below for `to_parquet`/
`read_parquet` — same exact-dtype round trip, no arbitrary-code risk.
"""
import json
import os
import pickle
import re
import sqlite3
import shutil
import tempfile
import threading
import uuid
from functools import wraps
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

# Defaults to <repo>/backend/data — override with SG_INSIGHT_DATA_DIR for a
# different disk location (e.g. a mounted volume in a container).
DATA_DIR = Path(os.environ.get("SG_INSIGHT_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
DB_PATH = DATA_DIR / "sessions.db"
VERSIONS_DIR = DATA_DIR / "versions"
_STORAGE_LOCK = threading.RLock()
MIN_FREE_DISK_BYTES = int(os.getenv("SG_INSIGHT_MIN_FREE_DISK_MB", "100")) * 1024 * 1024


class StorageCapacityError(RuntimeError):
    """Persistent storage is too close to its configured safety floor."""


def _ensure_capacity(required_bytes: int = 0) -> None:
    free_bytes = shutil.disk_usage(DATA_DIR).free
    if free_bytes < MIN_FREE_DISK_BYTES + max(0, required_bytes):
        raise StorageCapacityError("Persistent storage is low. Create a backup or free disk space before continuing.")


def storage_locked(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _STORAGE_LOCK:
            return function(*args, **kwargs)
    return wrapped


def _ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    VERSIONS_DIR.mkdir(parents=True, exist_ok=True)


@contextmanager
def _connect():
    _ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Create tables if they don't exist yet. Safe to call every startup."""
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                dataset_id TEXT PRIMARY KEY,
                owner_id TEXT,
                filename TEXT NOT NULL,
                investigation_goal TEXT,
                goal_keywords TEXT NOT NULL,   -- JSON list
                pinned_charts TEXT NOT NULL,   -- JSON list of chart specs
                version_count INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS log_entries (
                dataset_id TEXT NOT NULL,
                version_index INTEGER NOT NULL,  -- 0-based: log[0] produced version 2
                step TEXT NOT NULL,
                action TEXT NOT NULL,
                column_name TEXT,
                reason TEXT NOT NULL,
                confidence REAL,
                params TEXT NOT NULL,            -- JSON object
                timestamp TEXT NOT NULL,
                rows_affected INTEGER,
                result_summary TEXT,
                PRIMARY KEY (dataset_id, version_index)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS revoked_sessions (
                session_id TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_revoked_sessions_expiry ON revoked_sessions(expires_at)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                username_key TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
        """)
    ensure_schema()  # additive migrations (last-activity column) for databases created by any earlier version


def _user_values(username: str, password_hash: str) -> tuple[str, str, str]:
    display_name = username.strip()
    username_key = display_name.casefold()
    if not 3 <= len(display_name) <= 64 or any(not (ch.isalnum() or ch in "._-") for ch in display_name):
        raise ValueError("Username must be 3–64 letters, digits, dots, underscores or hyphens.")
    if not isinstance(password_hash, str) or not password_hash.startswith("scrypt$"):
        raise ValueError("A scrypt password hash is required.")
    return str(uuid.uuid4()), display_name, username_key


def _insert_user(conn, user_id: str, display_name: str, username_key: str, password_hash: str) -> dict:
    try:
        conn.execute(
            "INSERT INTO users(user_id, username, username_key, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, display_name, username_key, password_hash, datetime.now(timezone.utc).isoformat()),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("That username is already provisioned.") from exc
    return {"user_id": user_id, "username": display_name}


def create_user(username: str, password_hash: str) -> dict:
    """Create an account through an operator-only management path."""
    user_id, display_name, username_key = _user_values(username, password_hash)
    with _connect() as conn:
        return _insert_user(conn, user_id, display_name, username_key, password_hash)


def create_first_user(username: str, password_hash: str) -> dict:
    """Atomically create the sole bootstrap account; simultaneous public setup attempts cannot add more users."""
    init_db()
    user_id, display_name, username_key = _user_values(username, password_hash)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("Initial account setup is already complete.")
        return _insert_user(conn, user_id, display_name, username_key, password_hash)


def get_user(username: str) -> Optional[dict]:
    if not isinstance(username, str):
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT user_id, username, password_hash, active FROM users WHERE username_key = ?",
            (username.strip().casefold(),),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: str) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute("SELECT user_id, username, active FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_password_hash(user_id: str) -> Optional[str]:
    with _connect() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return row["password_hash"] if row else None


def list_users() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT user_id, username, active, created_at FROM users ORDER BY username_key").fetchall()
    return [dict(r) for r in rows]


def set_user_password(username: str, password_hash: str) -> Optional[str]:
    """Operator-only reset. Returns the user id, or None when there is no such account."""
    if not isinstance(password_hash, str) or not password_hash.startswith("scrypt$"):
        raise ValueError("A scrypt password hash is required.")
    user = get_user(username)
    if not user:
        return None
    with _connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (password_hash, user["user_id"]))
    return user["user_id"]


def set_user_active(username: str, active: bool) -> Optional[str]:
    """Disabling keeps every dataset; it only blocks sign-in and existing sessions."""
    user = get_user(username)
    if not user:
        return None
    with _connect() as conn:
        conn.execute("UPDATE users SET active = ? WHERE user_id = ?", (int(active), user["user_id"]))
    return user["user_id"]


def user_count() -> int:
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM users WHERE active = 1").fetchone()[0])


def account_store_configured() -> bool:
    with _connect() as conn:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()
        if exists is None:
            return False
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def list_owner_ids() -> list[str]:
    with _connect() as conn:
        rows = conn.execute("SELECT DISTINCT owner_id FROM sessions WHERE owner_id IS NOT NULL").fetchall()
    return [r["owner_id"] for r in rows]


def list_unowned_sessions() -> list[str]:
    """Return only IDs of quarantined legacy datasets; never deserialize their pickle files."""
    with _connect() as conn:
        rows = conn.execute("SELECT dataset_id FROM sessions WHERE owner_id IS NULL ORDER BY dataset_id").fetchall()
    return [r["dataset_id"] for r in rows]


def assign_unowned_session(dataset_id: str, owner_id: str) -> bool:
    """Explicit offline migration primitive; only changes an unowned row and never picks an owner automatically."""
    dataset_id = _validated_dataset_id(dataset_id)
    try:
        owner_id = str(uuid.UUID(owner_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid owner ID") from exc
    with _connect() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE user_id = ? AND active = 1", (owner_id,)).fetchone()
        if exists is None:
            raise ValueError("The target account does not exist or is inactive.")
        return conn.execute(
            "UPDATE sessions SET owner_id = ? WHERE dataset_id = ? AND owner_id IS NULL",
            (owner_id, dataset_id),
        ).rowcount == 1


def _validated_dataset_id(dataset_id: str) -> str:
    """Accept only canonical UUID strings before using IDs in filesystem paths."""
    if not isinstance(dataset_id, str):
        raise ValueError("Invalid dataset ID")
    try:
        normalized = str(uuid.UUID(dataset_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid dataset ID") from exc
    if normalized != dataset_id:
        raise ValueError("Dataset ID must be a canonical UUID")
    return normalized


def _version_path(dataset_id: str, version_number: int) -> Path:
    dataset_id = _validated_dataset_id(dataset_id)
    if isinstance(version_number, bool) or not isinstance(version_number, int) or version_number < 1:
        raise ValueError("Invalid version number")
    return VERSIONS_DIR / dataset_id / f"v{version_number}.pkl"


_ASIDE_NAME = re.compile(r"(?:redo|arch)-[0-9a-f]{32}\.pkl")


def _aside_path(dataset_id: str, filename: str) -> Path:
    dataset_id = _validated_dataset_id(dataset_id)
    if not isinstance(filename, str) or not _ASIDE_NAME.fullmatch(filename):
        raise ValueError("Invalid snapshot file name")
    return VERSIONS_DIR / dataset_id / filename


@storage_locked
def write_aside_frame(dataset_id: str, df: pd.DataFrame, prefix: str = "redo") -> str:
    """Durably store a dataset version that has left the active history (undo / restore) so it can be brought back.
    Returns the snapshot's file name. Written atomically; never overwrites an existing file."""
    dataset_id = _validated_dataset_id(dataset_id)
    if prefix not in {"redo", "arch"}:
        raise ValueError("Invalid snapshot prefix")
    _ensure_dirs()
    session_dir = VERSIONS_DIR / dataset_id
    session_dir.mkdir(parents=True, exist_ok=True)
    _ensure_capacity(int(df.memory_usage(index=True, deep=True).sum()))
    name = f"{prefix}-{uuid.uuid4().hex}.pkl"
    with tempfile.NamedTemporaryFile(dir=session_dir, prefix=".aside-", suffix=".tmp", delete=False) as f:
        temporary = Path(f.name)
        pickle.dump(df, f, protocol=pickle.HIGHEST_PROTOCOL)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, session_dir / name)
    return name


@storage_locked
def read_aside_frame(dataset_id: str, filename: str) -> pd.DataFrame:
    path = _aside_path(dataset_id, filename)
    if not path.is_file():
        raise RuntimeError("A saved snapshot needed for this operation is missing on disk; nothing was changed.")
    try:
        with open(path, "rb") as f:
            return pickle.load(f)
    except Exception as exc:
        raise RuntimeError("A saved snapshot is corrupt and could not be loaded; nothing was changed.") from exc


@storage_locked
def save_session(session, *, write_current_version: bool = False, retire_numbers=()) -> None:
    """
    Upserts everything about `session`: metadata, the full action log
    (small — cheap to rewrite wholesale each time), and any version
    DataFrames not yet on disk. A version file beyond the session's current
    version count is deleted ONLY when the caller lists it in `retire_numbers`
    (its content has already been preserved as a redo/archive snapshot).
    Nothing else is ever unlinked here: undo/restore must not destroy history.
    """
    dataset_id = _validated_dataset_id(session.dataset_id)
    owner_id = getattr(session, "owner_id", None)
    if not isinstance(owner_id, str) or not owner_id:
        raise ValueError("Dataset owner is required before persistence.")
    _ensure_dirs()
    with _connect() as conn:
        existing = conn.execute("SELECT owner_id FROM sessions WHERE dataset_id = ?", (dataset_id,)).fetchone()
        if existing is not None and existing["owner_id"] != owner_id:
            raise PermissionError("Dataset is not available to this account.")
    session_dir = VERSIONS_DIR / dataset_id
    session_dir.mkdir(parents=True, exist_ok=True)

    existing_numbers = {int(p.stem[1:]) for p in session_dir.glob("v*.pkl")}
    current_numbers = set(range(1, session.version_number + 1))

    # Publish complete version files atomically before metadata can reference them.
    versions_to_write = current_numbers - existing_numbers
    if write_current_version:
        versions_to_write.add(session.version_number)
    if versions_to_write:
        required = sum(int(session.versions[n - 1].memory_usage(index=True, deep=True).sum()) for n in versions_to_write)
        _ensure_capacity(required)
    for n in versions_to_write:
        destination = _version_path(session.dataset_id, n)
        with tempfile.NamedTemporaryFile(dir=session_dir, prefix=f".v{n}-", suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            pickle.dump(session.versions[n - 1], f, protocol=pickle.HIGHEST_PROTOCOL)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, destination)

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO sessions
                (dataset_id, owner_id, filename, investigation_goal, goal_keywords,
                 pinned_charts, version_count, created_at, history_extra)
            VALUES (?, ?, ?, ?, ?, ?, ?,
                    COALESCE((SELECT created_at FROM sessions WHERE dataset_id = ?), ?), ?)
            ON CONFLICT(dataset_id) DO UPDATE SET
                owner_id = excluded.owner_id,
                filename = excluded.filename,
                investigation_goal = excluded.investigation_goal,
                goal_keywords = excluded.goal_keywords,
                pinned_charts = excluded.pinned_charts,
                version_count = excluded.version_count,
                history_extra = excluded.history_extra
            WHERE sessions.owner_id = excluded.owner_id
            """,
            (
                session.dataset_id, owner_id, session.filename, session.investigation_goal,
                json.dumps(session.goal_keywords), json.dumps(session.pinned_charts),
                session.version_number,
                session.dataset_id, datetime.now(timezone.utc).isoformat(),
                json.dumps({"redo": list(getattr(session, "redo_stack", [])),
                            "archived": list(getattr(session, "archived_branches", []))}),
            ),
        )
        conn.execute("DELETE FROM log_entries WHERE dataset_id = ?", (session.dataset_id,))
        for i, entry in enumerate(session.log):
            conn.execute(
                """
                INSERT INTO log_entries
                    (dataset_id, version_index, step, action, column_name, reason,
                     confidence, params, timestamp, rows_affected, result_summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.dataset_id, i, entry.step, entry.action, entry.column, entry.reason,
                    entry.confidence, json.dumps(entry.params), entry.timestamp,
                    entry.rows_affected, entry.result_summary,
                ),
            )

    # Only version files whose content already lives on as a redo/archive snapshot may be removed, and only after
    # the new authoritative metadata is committed. Any other file beyond the count is left untouched.
    for n in (set(retire_numbers) & (existing_numbers - current_numbers)):
        try:
            _version_path(session.dataset_id, n).unlink(missing_ok=True)
        except OSError:
            # Stale versions are safe orphans; readiness and future backups can report them.
            pass


@storage_locked
def load_session_data(dataset_id: str, owner_id: str | None = None) -> Optional[dict]:
    """
    Returns a plain dict shaped for `session_store.py` to rebuild a
    DatasetSession + its ActionLogEntry list from, or None if this
    dataset_id was never persisted (e.g. genuinely doesn't exist).
    """
    dataset_id = _validated_dataset_id(dataset_id)
    if owner_id is None:
        from app.core.request_identity import current_owner_id
        owner_id = current_owner_id()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE dataset_id = ?", (dataset_id,)).fetchone()
        # Existing rows have a NULL owner until explicitly migrated. Never
        # load their pickle files or assign them to whichever user asks first.
        if row is None or row["owner_id"] != owner_id:
            return None
        log_rows = conn.execute(
            "SELECT * FROM log_entries WHERE dataset_id = ? ORDER BY version_index ASC",
            (dataset_id,),
        ).fetchall()

    session_dir = VERSIONS_DIR / dataset_id
    versions = []
    for n in range(1, row["version_count"] + 1):
        path = _version_path(dataset_id, n)
        if not path.exists():
            raise RuntimeError(
                f"Session {dataset_id} is missing its version {n} file on disk ({path}) — "
                f"the data/ directory may have been partially deleted."
            )
        try:
            with open(path, "rb") as f:
                versions.append(pickle.load(f))
        except Exception as exc:
            raise RuntimeError(f"Stored dataset version {n} is corrupt and could not be loaded.") from exc

    log = [
        {
            "step": r["step"], "action": r["action"], "column": r["column_name"],
            "reason": r["reason"], "confidence": r["confidence"],
            "params": json.loads(r["params"]), "timestamp": r["timestamp"],
            "rows_affected": r["rows_affected"], "result_summary": r["result_summary"],
        }
        for r in log_rows
    ]
    # The log must have exactly one entry per version after the original. A mismatch (older build, interrupted write)
    # is repaired in memory only -- never by deleting anything -- so the UI keeps working and nothing is lost.
    expected_log = len(versions) - 1
    if len(log) > expected_log:
        log = log[:expected_log]
    while len(log) < expected_log:
        log.append({"step": "unknown", "action": "unknown", "column": None,
                    "reason": "Action-log entry missing from storage for this version.", "confidence": None,
                    "params": {}, "timestamp": datetime.now(timezone.utc).isoformat(),
                    "rows_affected": None, "result_summary": "Log entry unavailable (recovered after inconsistent storage)."})
    try:
        extra = json.loads(row["history_extra"]) if "history_extra" in row.keys() and row["history_extra"] else {}
    except ValueError:
        extra = {}
    if not isinstance(extra, dict):
        extra = {}

    return {
        "filename": row["filename"],
        "owner_id": row["owner_id"],
        "investigation_goal": row["investigation_goal"],
        "goal_keywords": json.loads(row["goal_keywords"]),
        "pinned_charts": json.loads(row["pinned_charts"]),
        "versions": versions,
        "log": log,
        "redo": extra.get("redo") if isinstance(extra.get("redo"), list) else [],
        "archived": extra.get("archived") if isinstance(extra.get("archived"), list) else [],
    }


@storage_locked
def list_sessions(owner_id: str) -> list[dict]:
    """Metadata only (never opens a pickle): the caller's datasets, most recently used first."""
    ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT dataset_id, filename, investigation_goal, pinned_charts, version_count, created_at, touched_at "
            "FROM sessions WHERE owner_id = ? ORDER BY COALESCE(touched_at, created_at) DESC, created_at DESC",
            (owner_id,),
        ).fetchall()
    out = []
    for r in rows:
        try:
            pinned = len(json.loads(r["pinned_charts"]))
        except ValueError:
            pinned = 0
        out.append({"dataset_id": r["dataset_id"], "filename": r["filename"],
                    "investigation_goal": r["investigation_goal"], "version_count": int(r["version_count"]),
                    "pinned_chart_count": pinned, "created_at": r["created_at"],
                    "last_used_at": r["touched_at"] or r["created_at"]})
    return out


@storage_locked
def audit_sessions() -> list[dict]:
    """Read-only consistency report between the database and the files on disk. Fixes nothing, deletes nothing."""
    issues: list[dict] = []
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM sessions").fetchall()
        log_counts = {r[0]: r[1] for r in conn.execute("SELECT dataset_id, COUNT(*) FROM log_entries GROUP BY dataset_id")}
    for row in rows:
        dataset_id = row["dataset_id"]
        count = int(row["version_count"])
        session_dir = VERSIONS_DIR / dataset_id
        present = {int(p.stem[1:]) for p in session_dir.glob("v*.pkl") if p.stem[1:].isdigit()} if session_dir.is_dir() else set()
        for n in range(1, count + 1):
            if n not in present:
                issues.append({"dataset_id": dataset_id, "issue": "missing_version_file", "version": n})
        referenced = set()
        try:
            extra = json.loads(row["history_extra"]) if row["history_extra"] else {}
        except ValueError:
            extra = {}
            issues.append({"dataset_id": dataset_id, "issue": "unreadable_history_extra"})
        entries = list(extra.get("redo", []))
        for branch in extra.get("archived", []):
            entries.extend(branch.get("entries", []))
        for entry in entries:
            name = entry.get("file")
            referenced.add(name)
            if not (session_dir / str(name)).is_file():
                issues.append({"dataset_id": dataset_id, "issue": "missing_snapshot_file", "file": name})
        for n in sorted(present - set(range(1, count + 1))):
            issues.append({"dataset_id": dataset_id, "issue": "orphan_version_file", "version": n})
        if log_counts.get(dataset_id, 0) != count - 1:
            issues.append({"dataset_id": dataset_id, "issue": "log_count_mismatch",
                           "log_entries": log_counts.get(dataset_id, 0), "expected": count - 1})
    return issues


@storage_locked
def check_storage() -> None:
    """Check SQLite integrity and confirm every indexed version is present."""
    with _connect() as conn:
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError("SQLite storage failed its integrity check")
        rows = conn.execute("SELECT dataset_id, version_count FROM sessions").fetchall()
    for row in rows:
        dataset_id = _validated_dataset_id(row["dataset_id"])
        count = int(row["version_count"])
        if count < 1:
            raise RuntimeError("Stored session has an invalid version count")
        for number in range(1, count + 1):
            path = _version_path(dataset_id, number)
            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError(f"Stored dataset version {number} is missing or empty")
    if shutil.disk_usage(DATA_DIR).free < MIN_FREE_DISK_BYTES:
        raise RuntimeError("Persistent storage is below its configured free-space reserve")


def _backup_before_migration(conn, label: str) -> None:
    """One-time consistent copy of the database next to it before a schema change. Never overwrites an existing copy."""
    target = DATA_DIR / f"sessions.db.pre-{label}.bak"
    if target.exists():
        return
    temporary = target.with_suffix(".bak.tmp")
    temporary.unlink(missing_ok=True)
    copy = sqlite3.connect(temporary)
    try:
        conn.backup(copy)
    finally:
        copy.close()
    os.replace(temporary, target)


_DATASET_SCOPED_TABLES = ("copilot_proposals", "recommendation_status", "recommendation_events")


@storage_locked
def ensure_schema() -> None:
    """Additive migrations. Legacy datasets remain quarantined with a NULL owner."""
    with _connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
        if cols and "touched_at" not in cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN touched_at TEXT")
        if cols and "owner_id" not in cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN owner_id TEXT")
        if cols and "history_extra" not in cols:
            # Redo stack + archived (branched-off) history as JSON. NULL on every pre-existing row == "none".
            _backup_before_migration(conn, "history-extra")
            conn.execute("ALTER TABLE sessions ADD COLUMN history_extra TEXT")
        if cols and "content_hash" not in cols:
            _backup_before_migration(conn, "content-hash")
            conn.execute("ALTER TABLE sessions ADD COLUMN content_hash TEXT")


@storage_locked
def set_content_hash(dataset_id: str, owner_id: str, digest: str) -> None:
    ensure_schema()
    with _connect() as conn:
        conn.execute("UPDATE sessions SET content_hash = ? WHERE dataset_id = ? AND owner_id = ?",
                     (digest, _validated_dataset_id(dataset_id), owner_id))


@storage_locked
def find_by_content_hash(owner_id: str, digest: str) -> Optional[str]:
    """The caller's own most recently used dataset created from exactly these file bytes."""
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT dataset_id FROM sessions WHERE owner_id = ? AND content_hash = ? "
                           "ORDER BY COALESCE(touched_at, created_at) DESC LIMIT 1", (owner_id, digest)).fetchone()
    return row["dataset_id"] if row else None


@storage_locked
def touch(dataset_id: str) -> None:
    dataset_id = _validated_dataset_id(dataset_id)
    ensure_schema()
    with _connect() as conn:
        conn.execute("UPDATE sessions SET touched_at = ? WHERE dataset_id = ?",
                     (datetime.now(timezone.utc).isoformat(), dataset_id))


@storage_locked
def list_activity(owner_id: str | None = None) -> list[tuple[str, str]]:
    """[(dataset_id, last_activity_iso)] oldest first; last activity falls back to creation time."""
    ensure_schema()
    with _connect() as conn:
        if owner_id is None:
            rows = conn.execute("SELECT dataset_id, COALESCE(touched_at, created_at) AS last FROM sessions ORDER BY last").fetchall()
        else:
            rows = conn.execute("SELECT dataset_id, COALESCE(touched_at, created_at) AS last FROM sessions WHERE owner_id = ? ORDER BY last", (owner_id,)).fetchall()
    return [(r["dataset_id"], r["last"]) for r in rows]


@storage_locked
def delete_session(dataset_id: str, owner_id: str | None = None) -> bool:
    """Remove one dataset's rows (session, log, proposals, recommendation history) and every version file.
    Authentication state (revoked_sessions) is deliberately never touched. True if anything existed."""
    dataset_id = _validated_dataset_id(dataset_id)
    if owner_id is None:
        from app.core.request_identity import current_owner_id
        owner_id = current_owner_id()
    session_dir = VERSIONS_DIR / dataset_id
    existed = session_dir.exists()
    with _connect() as conn:
        removed = conn.execute("DELETE FROM sessions WHERE dataset_id = ? AND owner_id = ?", (dataset_id, owner_id)).rowcount
        if not removed:
            return False
        conn.execute("DELETE FROM log_entries WHERE dataset_id = ?", (dataset_id,))
        present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in _DATASET_SCOPED_TABLES:
            if table in present:
                conn.execute(f"DELETE FROM {table} WHERE dataset_id = ?", (dataset_id,))
    if existed:
        shutil.rmtree(session_dir, ignore_errors=True)
    return existed or removed > 0
