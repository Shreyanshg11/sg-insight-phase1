"""
Dataset session store.

Kept in-memory as a plain dict of DatasetSession objects for the request
hot-path (no serialization on every read), backed by app.core.persistence
underneath: every mutation (push_version, undo, restore_to, pinned chart
add/remove) writes straight through to disk, and a session missing from the
in-memory cache is lazily loaded from disk on first access — so restarting
the backend process doesn't lose datasets, only the in-memory cache of them.
"""
import contextlib
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
import re
import hashlib
import pandas as pd
import uuid
import os
from dataclasses import asdict


MAX_SESSION_VERSIONS = 100
MAX_SESSION_MEMORY_BYTES = int(os.getenv("SG_INSIGHT_MAX_SESSION_MEMORY_MB", "768")) * 1024 * 1024


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value >= 0 else default


# Memory budget for ALL datasets held in RAM (0 = off). Least-recently-used sessions are unloaded (their data stays on disk
# and reloads on next use) to make room; a new dataset that cannot fit at all is rejected.
MAX_TOTAL_MEMORY_BYTES = int(_env_float("SG_INSIGHT_MAX_TOTAL_MEMORY_MB", 0) * 1024 * 1024)
# At the SG_INSIGHT_MAX_SESSIONS cap a new dataset may only replace sessions idle at least this long; otherwise it is refused.
EVICT_MIN_IDLE_SECONDS = _env_float("SG_INSIGHT_EVICT_MIN_IDLE_MINUTES", 15) * 60


def _frame_bytes(df: pd.DataFrame) -> int:
    return int(df.memory_usage(index=True, deep=True).sum())


def frame_fingerprint(df: pd.DataFrame) -> str:
    """Stable content identity of a dataset version (columns, dtypes, every cell). Two different versions that happen
    to share a version NUMBER (e.g. after undo + a different cleaning step) never share a fingerprint."""
    digest = hashlib.sha256()
    digest.update(repr([(str(c), str(t)) for c, t in zip(df.columns, df.dtypes)]).encode("utf-8"))
    digest.update(str(len(df)).encode("ascii"))
    if len(df.columns):
        hashed = pd.util.hash_pandas_object(df, index=False).to_numpy()
        digest.update(hashed.tobytes())
    return digest.hexdigest()[:32]


class DatasetCapacityError(ValueError):
    """The server is temporarily full (nothing can be evicted safely). Retry later; not the caller's fault."""


class DatasetResourceLimitError(ValueError):
    """A dataset session would exceed configured memory/history limits."""

from app.core import model_cache, persistence
from app.core.request_identity import current_owner_id

# Small stopword list for pulling candidate "topic" words out of a free-text
# investigation goal (e.g. "find why revenue dropped" -> {"revenue", "dropped"}).
# Deliberately simple and explainable — no NLP model, just noun-ish token
# extraction, so goal-relevance can always be traced back to a literal word match.
_GOAL_STOPWORDS = {
    "find", "why", "the", "a", "an", "is", "are", "was", "were", "did", "does",
    "do", "to", "of", "in", "on", "for", "and", "or", "what", "how", "which",
    "understand", "explain", "investigate", "analyze", "analyse", "check",
    "see", "look", "at", "my", "our", "this", "that", "there", "has", "have",
}


def _extract_goal_keywords(investigation_goal: Optional[str]) -> List[str]:
    if not investigation_goal:
        return []
    tokens = re.findall(r"[a-zA-Z]+", investigation_goal.lower())
    return [t for t in tokens if t not in _GOAL_STOPWORDS and len(t) > 2]


@dataclass
class ActionLogEntry:
    """One entry in the Analyst Notebook — every cleaning action logs one of
    these. Timestamp/rows_affected/result_summary exist specifically so the
    notebook can show a reproducible, human-readable trail, not just a step name."""
    step: str            # e.g. "missing_value_center"
    action: str          # e.g. "impute_median"
    column: Optional[str]
    reason: str
    confidence: Optional[float]
    params: dict = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    rows_affected: Optional[int] = None
    result_summary: Optional[str] = None


@dataclass
class DatasetSession:
    dataset_id: str
    filename: str
    investigation_goal: Optional[str] = None
    goal_keywords: List[str] = field(default_factory=list)
    versions: List[pd.DataFrame] = field(default_factory=list)  # index 0 = original
    log: List[ActionLogEntry] = field(default_factory=list)
    pinned_charts: List[dict] = field(default_factory=list)  # Dashboard Builder (#17) chart specs
    owner_id: str = "local"
    # Versions that left the active history through undo/restore, newest-removed LAST (so .pop() is the next redo).
    # Each entry: {"file", "rows", "columns", "log": <ActionLogEntry fields>}. Frames live on disk, not in RAM.
    redo_stack: List[dict] = field(default_factory=list)
    # Redo chains that a new action branched away from. Kept (never deleted) so they stay recoverable:
    # {"id", "archived_at", "base_version", "base_fingerprint", "entries": [...same shape, redo order...]}
    archived_branches: List[dict] = field(default_factory=list)

    def _persist(self, write_current_version: bool = False, retire_numbers=()):
        persistence.save_session(self, write_current_version=write_current_version, retire_numbers=retire_numbers)

    @property
    def current(self) -> pd.DataFrame:
        return self.versions[-1]

    @property
    def version_number(self) -> int:
        return len(self.versions)  # V1 = original, V2 = first cleaning action, ...

    def memory_bytes(self) -> int:
        """Approximate RAM held by this session's versions (cached until the version list changes)."""
        key = tuple(id(version) for version in self.versions)
        if getattr(self, "_mem_key", None) != key:
            self._mem_bytes = sum(_frame_bytes(version) for version in self.versions)
            self._mem_key = key
        return self._mem_bytes

    def push_version(self, df: pd.DataFrame, log_entry: ActionLogEntry):
        owner = getattr(self, "_owner", None)       # the SessionStore that registered this session (None for a standalone object)
        with (owner._capacity_lock if owner is not None else contextlib.nullcontext()):
            if self.version_number >= MAX_SESSION_VERSIONS:
                raise DatasetResourceLimitError(f"A dataset can retain at most {MAX_SESSION_VERSIONS} versions.")
            new_bytes = _frame_bytes(df)
            if self.memory_bytes() + new_bytes > MAX_SESSION_MEMORY_BYTES:
                limit_mb = MAX_SESSION_MEMORY_BYTES // (1024 * 1024)
                raise DatasetResourceLimitError(f"Dataset version history exceeds the {limit_mb}MB memory limit. Export or undo older work before continuing.")
            if owner is not None:
                owner._reserve_for_growth(self, new_bytes)   # server-wide budget, checked BEFORE anything is committed
            old_redo, old_archived = self.redo_stack, self.archived_branches
            self._archive_redo_stack()                       # a new action must not silently destroy the redo chain
            self.versions.append(df)
            self.log.append(log_entry)
            try:
                self._persist(write_current_version=True)
            except Exception:
                self.versions.pop()
                self.log.pop()
                self.redo_stack, self.archived_branches = old_redo, old_archived
                raise

    # -- history navigation ---------------------------------------------------------------------------------------
    def current_fingerprint(self) -> str:
        """Content identity of the current version (cached per DataFrame object)."""
        frame = self.current
        cached = getattr(self, "_fp_cache", None)
        if cached is None or cached[0] is not frame:
            cached = (frame, frame_fingerprint(frame))
            self._fp_cache = cached
        return cached[1]

    def _stash(self, frames_and_logs) -> List[dict]:
        """Write versions that are leaving the active history to disk; returns redo-stack entries (same order)."""
        written: List[dict] = []
        try:
            for frame, log_entry in frames_and_logs:
                name = persistence.write_aside_frame(self.dataset_id, frame, "redo")
                written.append({"file": name, "rows": int(len(frame)), "columns": int(len(frame.columns)),
                                "log": asdict(log_entry) if log_entry is not None else None})
        except Exception:
            self._discard_snapshots(written)       # nothing references these yet; they are our own fresh files
            raise
        return written

    def _discard_snapshots(self, entries) -> None:
        for entry in entries:
            try:
                persistence._aside_path(self.dataset_id, entry["file"]).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def _archive_redo_stack(self) -> None:
        """A new action branches away from the redo chain: keep the chain as a recoverable archived branch."""
        if not self.redo_stack:
            return
        self.archived_branches.append({
            "id": uuid.uuid4().hex, "archived_at": datetime.now(timezone.utc).isoformat(),
            "base_version": self.version_number, "base_fingerprint": self.current_fingerprint(),
            "entries": list(self.redo_stack),
        })
        self.redo_stack = []

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def undo(self) -> bool:
        """Steps back one version. The removed version is kept on the redo stack, never destroyed."""
        if len(self.versions) <= 1:
            return False
        removed_version = self.versions[-1]
        removed_log = self.log[-1] if self.log else None
        entries = self._stash([(removed_version, removed_log)])
        old_redo = self.redo_stack
        self.versions.pop()
        if self.log:
            self.log.pop()
        self.redo_stack = old_redo + entries
        try:
            self._persist(retire_numbers=(len(self.versions) + 1,))
        except Exception:
            self.versions.append(removed_version)
            if removed_log is not None:
                self.log.append(removed_log)
            self.redo_stack = old_redo
            self._discard_snapshots(entries)
            raise
        return True

    def redo(self) -> bool:
        """Re-applies the most recently undone/restored-over version."""
        if not self.redo_stack:
            return False
        owner = getattr(self, "_owner", None)
        with (owner._capacity_lock if owner is not None else contextlib.nullcontext()):
            entry = self.redo_stack[-1]
            if self.version_number >= MAX_SESSION_VERSIONS:
                raise DatasetResourceLimitError(f"A dataset can retain at most {MAX_SESSION_VERSIONS} versions.")
            frame = persistence.read_aside_frame(self.dataset_id, entry["file"])
            new_bytes = _frame_bytes(frame)
            if self.memory_bytes() + new_bytes > MAX_SESSION_MEMORY_BYTES:
                limit_mb = MAX_SESSION_MEMORY_BYTES // (1024 * 1024)
                raise DatasetResourceLimitError(f"Dataset version history exceeds the {limit_mb}MB memory limit.")
            if owner is not None:
                owner._reserve_for_growth(self, new_bytes)
            log_entry = ActionLogEntry(**entry["log"]) if entry.get("log") else ActionLogEntry(
                step="unknown", action="redo", column=None, reason="Restored from redo history.", confidence=None)
            self.redo_stack = self.redo_stack[:-1]
            self.versions.append(frame)
            self.log.append(log_entry)
            try:
                self._persist(write_current_version=True)
            except Exception:
                self.versions.pop()
                self.log.pop()
                self.redo_stack = self.redo_stack + [entry]
                raise
            # The snapshot's content now lives in v<N>.pkl; the redo file is kept anyway (storage is cheap, loss is not).
            return True

    def restore_to(self, version_number: int) -> bool:
        """Jumps directly to an earlier version (#10). Versions after it are NOT lost: they move onto the redo stack
        (V2..Vn in order), so Redo walks forward again, and a later new action archives them as a recoverable branch."""
        if version_number < 1 or version_number > self.version_number:
            return False
        if version_number == self.version_number:
            return True
        removed = list(zip(self.versions[version_number:], self.log[version_number - 1:]))
        entries = self._stash(reversed(removed))            # newest first -> the version right after the target ends up on top
        old_versions, old_log, old_redo = self.versions, self.log, self.redo_stack
        retired = range(version_number + 1, len(old_versions) + 1)
        self.versions = self.versions[:version_number]
        self.log = self.log[:version_number - 1]
        self.redo_stack = old_redo + entries
        try:
            self._persist(retire_numbers=tuple(retired))
        except Exception:
            self.versions, self.log, self.redo_stack = old_versions, old_log, old_redo
            self._discard_snapshots(entries)
            raise
        return True

    def recover_branch(self, branch_id: str) -> bool:
        """Makes an archived branch the redo chain again (only valid at the version it branched from)."""
        branch = next((b for b in self.archived_branches if b.get("id") == branch_id), None)
        if branch is None:
            return False
        if self.version_number != branch.get("base_version") or self.current_fingerprint() != branch.get("base_fingerprint"):
            raise ValueError(f"This branch continues from V{branch.get('base_version')}. Restore that version first, then recover the branch.")
        old_redo, old_archived = self.redo_stack, self.archived_branches
        remaining = [b for b in old_archived if b is not branch]
        if old_redo:
            remaining.append({"id": uuid.uuid4().hex, "archived_at": datetime.now(timezone.utc).isoformat(),
                              "base_version": self.version_number, "base_fingerprint": self.current_fingerprint(),
                              "entries": list(old_redo)})
        self.archived_branches = remaining
        self.redo_stack = list(branch["entries"])
        try:
            self._persist()
        except Exception:
            self.redo_stack, self.archived_branches = old_redo, old_archived
            raise
        return True

    def add_pinned_chart(self, spec: dict):
        self.pinned_charts.append(spec)
        try:
            self._persist()
        except Exception:
            self.pinned_charts.pop()
            raise

    def remove_pinned_chart(self, chart_id: str):
        old_charts = self.pinned_charts
        self.pinned_charts = [c for c in old_charts if c["id"] != chart_id]
        try:
            self._persist()
        except Exception:
            self.pinned_charts = old_charts
            raise

    def is_goal_relevant(self, column_name: str) -> bool:
        """Cheap, explainable relevance check: does the column name literally
        contain (or get contained by) one of the goal keywords? This is the
        mechanism threading the investigation goal through recommendations,
        quality prioritization, etc. — not a semantic/LLM match, so it's
        always possible to say exactly why something was flagged as relevant."""
        if not self.goal_keywords:
            return False
        col_lower = column_name.lower()
        return any(kw in col_lower or col_lower in kw for kw in self.goal_keywords)


class SessionStore:
    TOUCH_INTERVAL_SECONDS = 60
    MIN_IDLE_HOURS = 1  # a session used within the last hour is never purged, whatever the configuration

    def __init__(self):
        self._sessions: Dict[str, DatasetSession] = {}
        self._last_touch: Dict[str, float] = {}
        self._capacity_lock = threading.RLock()
        persistence.init_db()
        persistence.ensure_schema()

    def _touch(self, dataset_id: str) -> None:
        now = time.monotonic()
        if now - self._last_touch.get(dataset_id, -1e9) >= self.TOUCH_INTERVAL_SECONDS:
            self._last_touch[dataset_id] = now
            try:
                persistence.touch(dataset_id)
            except Exception:  # activity bookkeeping must never break a request
                logging.getLogger("sg_insight.sessions").exception("touch failed")

    def delete(self, dataset_id: str) -> bool:
        """Delete a dataset everywhere (memory and disk). True if it existed."""
        try:
            if self.get(dataset_id) is None:
                return False
        except DatasetResourceLimitError:      # too big to open here, but its owner can still delete it
            if persistence.load_session_data(dataset_id, owner_id=current_owner_id()) is None:
                return False
        self._sessions.pop(dataset_id, None)
        self._last_touch.pop(dataset_id, None)
        model_cache.pop(dataset_id)
        persistence.delete_session(dataset_id, owner_id=current_owner_id())
        return True

    def purge(self, ttl_hours: float = 0, max_sessions: int = 0) -> int:
        """Delete datasets idle longer than ttl_hours and, beyond max_sessions, the least recently used.
        0 disables a rule (the default), so nothing is ever removed unless an operator opts in."""
        owner_id = current_owner_id()
        activity = persistence.list_activity(owner_id=owner_id)
        doomed: list[str] = []
        if ttl_hours and ttl_hours > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=max(float(ttl_hours), self.MIN_IDLE_HOURS))
            doomed += [d for d, last in activity if datetime.fromisoformat(last) < cutoff]
        remaining = [d for d, _ in activity if d not in set(doomed)]
        if max_sessions and max_sessions > 0 and len(remaining) > max_sessions:
            floor = datetime.now(timezone.utc) - timedelta(hours=self.MIN_IDLE_HOURS)
            excess = remaining[: len(remaining) - int(max_sessions)]
            doomed += [d for d in excess if datetime.fromisoformat(dict(activity)[d]) < floor]
        removed = 0
        for d in doomed:
            self._sessions.pop(d, None)
            self._last_touch.pop(d, None)
            model_cache.pop(d)
            if persistence.delete_session(d, owner_id=owner_id):
                removed += 1
        return removed

    def _unload_to_fit(self, extra_bytes: int, keep: Optional[str] = None) -> None:
        """Unload least-recently-used sessions from RAM until `extra_bytes` fit in the memory budget. Unloading deletes
        nothing: every change is written through to disk, and get() reloads a session on demand."""
        budget = MAX_TOTAL_MEMORY_BYTES
        if budget <= 0:
            return
        candidates = sorted((s for s in self._sessions.values() if s.dataset_id != keep),
                            key=lambda s: self._last_touch.get(s.dataset_id, -1e9))
        used = sum(s.memory_bytes() for s in self._sessions.values())
        for session in candidates:
            if used + extra_bytes <= budget:
                break
            used -= session.memory_bytes()
            self._sessions.pop(session.dataset_id, None)
            self._last_touch.pop(session.dataset_id, None)

    def _reserve_for_growth(self, session: "DatasetSession", added_bytes: int) -> None:
        """Make the server-wide memory budget hold one more version of `session` (caller holds _capacity_lock). Only OTHER
        sessions are ever unloaded (RAM only, their data stays on disk); `session` itself is never evicted or deleted. If
        the grown history cannot fit even alone, the new version is refused and nothing about `session` has changed."""
        budget = MAX_TOTAL_MEMORY_BYTES
        if budget <= 0:
            return
        own = session.memory_bytes() + added_bytes
        if own > budget:
            raise DatasetResourceLimitError(
                f"Dataset version history exceeds the {budget // (1024 * 1024)}MB server memory budget. "
                "Export or undo older work before continuing.")
        registered = self._sessions.get(session.dataset_id) is session
        self._unload_to_fit(added_bytes + (0 if registered else session.memory_bytes()), keep=session.dataset_id)

    def _make_room(self, new_bytes: int) -> None:
        if MAX_TOTAL_MEMORY_BYTES > 0:
            if new_bytes > MAX_TOTAL_MEMORY_BYTES:
                raise DatasetResourceLimitError(
                    f"This dataset is too large for this server (memory budget {MAX_TOTAL_MEMORY_BYTES // (1024 * 1024)}MB).")
            self._unload_to_fit(new_bytes)
        cap = int(_env_float("SG_INSIGHT_MAX_SESSIONS", 0))
        if cap > 0:
            owner_id = current_owner_id()
            activity = persistence.list_activity(owner_id=owner_id)      # oldest first for this owner
            if len(activity) >= cap:
                floor = datetime.now(timezone.utc) - timedelta(seconds=EVICT_MIN_IDLE_SECONDS)
                idle = [d for d, last in activity if datetime.fromisoformat(last) < floor]
                needed = len(activity) - cap + 1
                if len(idle) < needed:                                  # never delete a dataset someone is actively using
                    raise DatasetCapacityError("The demo is at capacity right now. Please try again in a few minutes.")
                for d in idle[:needed]:
                    self._sessions.pop(d, None)
                    self._last_touch.pop(d, None)
                    model_cache.pop(d)
                    persistence.delete_session(d)

    def create(self, filename: str, df: pd.DataFrame, investigation_goal: Optional[str] = None) -> DatasetSession:
        new_bytes = _frame_bytes(df)
        if new_bytes > MAX_SESSION_MEMORY_BYTES:
            raise DatasetResourceLimitError(
                f"This dataset is too large for this server (limit {MAX_SESSION_MEMORY_BYTES // (1024 * 1024)}MB in memory).")
        with self._capacity_lock:
            self._make_room(new_bytes)
            return self._create_locked(filename, df, investigation_goal)

    def _create_locked(self, filename: str, df: pd.DataFrame, investigation_goal: Optional[str]) -> DatasetSession:
        dataset_id = str(uuid.uuid4())
        session = DatasetSession(
            dataset_id=dataset_id, filename=filename,
            investigation_goal=investigation_goal,
            goal_keywords=_extract_goal_keywords(investigation_goal),
            versions=[df], owner_id=current_owner_id(),
        )
        session._owner = self
        self._sessions[dataset_id] = session
        self._last_touch[dataset_id] = time.monotonic()               # a new dataset is the most recently used, not the oldest
        try:
            session._persist(write_current_version=True)  # write-through immediately, so even an un-touched upload survives a restart
        except Exception:
            self._sessions.pop(dataset_id, None)
            self._last_touch.pop(dataset_id, None)
            raise
        return session

    def get(self, dataset_id: str) -> Optional[DatasetSession]:
        if not isinstance(dataset_id, str):
            return None
        try:
            if str(uuid.UUID(dataset_id)) != dataset_id:
                return None
        except (ValueError, TypeError, AttributeError):
            return None

        owner_id = current_owner_id()
        if dataset_id in self._sessions:
            session = self._sessions[dataset_id]
            if session.owner_id != owner_id:
                return None
            self._touch(dataset_id)
            return session

        loaded = persistence.load_session_data(dataset_id, owner_id=owner_id)
        if loaded is None:
            return None

        session = DatasetSession(
            dataset_id=dataset_id,
            filename=loaded["filename"],
            investigation_goal=loaded["investigation_goal"],
            goal_keywords=loaded["goal_keywords"],
            versions=loaded["versions"],
            log=[ActionLogEntry(**entry) for entry in loaded["log"]],
            pinned_charts=loaded["pinned_charts"],
            owner_id=loaded["owner_id"],
            redo_stack=loaded.get("redo", []),
            archived_branches=loaded.get("archived", []),
        )
        if MAX_TOTAL_MEMORY_BYTES > 0:
            needed = session.memory_bytes()                            # every retained version, measured BEFORE it is registered
            if needed > MAX_TOTAL_MEMORY_BYTES:
                # It can never fit, so it is neither cached nor registered, and its saved data is left exactly as it is
                # (no touch, no delete): the operator can raise the budget or the owner can delete it.
                mb = 1024 * 1024
                raise DatasetResourceLimitError(
                    f"This dataset's saved history needs about {-(-needed // mb)}MB, more than the {MAX_TOTAL_MEMORY_BYTES // mb}MB "
                    "server memory budget, so it cannot be opened. Delete it or ask the operator to raise the limit.")
        session._owner = self
        with self._capacity_lock:
            self._sessions[dataset_id] = session
            self._unload_to_fit(0, keep=dataset_id)                    # a reload counts against the memory budget too
        self._touch(dataset_id)
        return session

    def require(self, dataset_id: str) -> DatasetSession:
        session = self.get(dataset_id)
        if session is None:
            raise KeyError(f"No dataset session found for id={dataset_id}")
        return session


# Single process-wide store. In-memory cache is per-process (fine for local
# dev / a single uvicorn worker); the SQLite + pickle-file layer underneath
# is what actually survives a restart. A multi-worker deployment would need
# the cache itself shared (e.g. Redis) since SQLite alone doesn't coordinate
# in-memory state across processes — out of scope for this phase.
store = SessionStore()

