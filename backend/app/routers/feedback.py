"""In-app bug reports and feature requests. Stores only what the reporter typed or attached, never dataset data."""
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from app.core import audit, persistence
from app.core.auth import auth_enabled
from app.core.rate_limit import limiter
from app.core.request_identity import current_owner_id

router = APIRouter(prefix="/api/feedback", tags=["feedback"])

Category = Literal["bug", "feature", "general"]
Severity = Literal["low", "medium", "high", "critical"]
Status = Literal["new", "under_review", "in_progress", "resolved", "closed"]
MAX_SCREENSHOT = 2 * 1024 * 1024
_MAGIC = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}


@contextmanager
def _db():
    """A connection that commits on success and is always closed, with the table in place."""
    with persistence._connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS feedback (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
            category TEXT NOT NULL, severity TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
            notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            screenshot BLOB, screenshot_type TEXT)""")
        yield conn


def require_admin() -> None:
    """Server-side gate: authentication must be on and the caller's account id listed by the operator."""
    admins = {a.strip() for a in os.getenv("SG_INSIGHT_ADMIN_USER_IDS", "").split(",") if a.strip()}
    if not auth_enabled() or current_owner_id() not in admins:
        raise HTTPException(status_code=404, detail="Not found.")


@router.post("", status_code=201)
@limiter.limit("5/minute")
async def submit(request: Request, title: str = Form(..., min_length=3, max_length=150),
                 description: str = Form(..., min_length=5, max_length=5000),
                 category: Category = Form("bug"), severity: Severity = Form("medium"),
                 screenshot: Optional[UploadFile] = File(None)):
    image, kind = None, None
    if screenshot is not None:
        image = await screenshot.read(MAX_SCREENSHOT + 1)
        if len(image) > MAX_SCREENSHOT:
            raise HTTPException(status_code=413, detail="Screenshot must be 2MB or smaller.")
        kind = next((t for magic, t in _MAGIC.items() if image.startswith(magic)), None)
        if kind is None:
            raise HTTPException(status_code=400, detail="Screenshot must be a PNG or JPEG image.")
    report_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
    with _db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM feedback WHERE owner_id = ?", (current_owner_id(),)).fetchone()[0]
        if count >= 100:
            raise HTTPException(status_code=429, detail="Report limit reached for this account.")
        conn.execute("INSERT INTO feedback (id, owner_id, title, description, category, severity, created_at, updated_at, "
                     "screenshot, screenshot_type) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (report_id, current_owner_id(), title, description, category, severity, now, now,
                      sqlite3.Binary(image) if image else None, kind))
    return {"id": report_id, "status": "new"}


@router.get("/admin")
def inbox(status: Optional[Status] = None, category: Optional[Category] = None, q: str = ""):
    require_admin()
    sql = ("SELECT id, owner_id, title, description, category, severity, status, notes, created_at, updated_at, "
           "screenshot IS NOT NULL AS has_screenshot FROM feedback WHERE 1=1")
    args: list = []
    if status:
        sql, args = sql + " AND status = ?", args + [status]
    if category:
        sql, args = sql + " AND category = ?", args + [category]
    if q.strip():
        sql += " AND (instr(lower(title), ?) > 0 OR instr(lower(description), ?) > 0)"
        args += [q.strip().lower()] * 2
    with _db() as conn:
        rows = conn.execute(sql + " ORDER BY created_at DESC LIMIT 200", args).fetchall()
    return {"reports": [dict(r) for r in rows]}


class Update(BaseModel):
    status: Optional[Status] = None
    note: Optional[str] = Field(default=None, max_length=2000)


@router.patch("/admin/{report_id}")
def update(report_id: str, body: Update):
    require_admin()
    now = datetime.now(timezone.utc).isoformat()
    entry = []
    if body.status:
        entry.append(f"status -> {body.status}")
    if body.note:
        entry.append(body.note.strip())
    line = f"[{now}] {'; '.join(entry)}\n" if entry else ""
    with _db() as conn:
        done = conn.execute("UPDATE feedback SET status = COALESCE(?, status), notes = notes || ?, updated_at = ? "
                            "WHERE id = ?", (body.status, line, now, report_id)).rowcount
    if not done:
        raise HTTPException(status_code=404, detail="Not found.")
    audit.record("feedback_updated", current_owner_id(), report_id)
    return {"id": report_id}


@router.get("/admin/{report_id}/screenshot")
def screenshot_file(report_id: str):
    require_admin()
    with _db() as conn:
        row = conn.execute("SELECT screenshot, screenshot_type FROM feedback WHERE id = ?", (report_id,)).fetchone()
    if not row or row["screenshot"] is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return Response(content=row["screenshot"], media_type=row["screenshot_type"],
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
