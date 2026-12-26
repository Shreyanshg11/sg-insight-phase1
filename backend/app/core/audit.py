"""Append-only record of security-relevant events. Never stores passwords, tokens or dataset content."""
import logging
import sqlite3
from datetime import datetime, timezone

from app.core import persistence

logger = logging.getLogger("sg_insight.audit")
_TABLE = ("CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
          "event TEXT NOT NULL, user_id TEXT NOT NULL, target TEXT NOT NULL)")


def _log_safe(value) -> str:
    """Keeps a value on one log line, so it cannot forge further entries."""
    text = str(value).replace("\r", "\\r").replace("\n", "\\n")
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def record(event: str, user_id: str = "", target: str = "") -> None:
    """Never raises: a full disk or locked database must not break the request being audited."""
    logger.info("audit event=%s user=%s target=%s", _log_safe(event), _log_safe(user_id), _log_safe(target))
    try:
        with persistence._connect() as conn:
            conn.execute(_TABLE)
            conn.execute("INSERT INTO audit_events (at, event, user_id, target) VALUES (?, ?, ?, ?)",
                         (datetime.now(timezone.utc).isoformat(), event, user_id, target))
    except (OSError, sqlite3.Error):
        logger.exception("audit event could not be stored")


def recent(limit: int = 100) -> list[dict]:
    with persistence._connect() as conn:
        conn.execute(_TABLE)
        rows = conn.execute("SELECT at, event, user_id, target FROM audit_events ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows.fetchall()]
