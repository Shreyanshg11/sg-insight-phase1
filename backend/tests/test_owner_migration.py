"""Migration and rollback against disposable temporary storage only."""
import uuid

import pandas as pd
import pytest

from app.core import owner_migration as om
from app.core import persistence
from app.core.request_identity import reset_current_owner_id, set_current_owner_id
from app.core.session_store import SessionStore


@pytest.fixture
def legacy(monkeypatch, tmp_path):
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()
    token = set_current_owner_id("local")
    session = SessionStore().create("old.csv", pd.DataFrame({"a": [1, 2]}))
    reset_current_owner_id(token)
    user = persistence.create_user("alice", "scrypt$test-only")
    return {"dataset_id": session.dataset_id, "user_id": user["user_id"], "root": tmp_path}


def _owner(dataset_id):
    with persistence._connect() as conn:
        return conn.execute("SELECT owner_id FROM sessions WHERE dataset_id = ?", (dataset_id,)).fetchone()[0]


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in (root / "versions").rglob("*.pkl")}


def _apply(plan, **kwargs):
    return om.apply("local", "alice", plan["plan_id"], "alice", **kwargs)


def test_preview_changes_nothing(legacy):
    before = persistence.DB_PATH.read_bytes()
    plan = om.preview("local", "alice")
    assert [d["dataset_id"] for d in plan["datasets"]] == [legacy["dataset_id"]]
    assert persistence.DB_PATH.read_bytes() == before and _owner(legacy["dataset_id"]) == "local"


def test_apply_then_rollback_keeps_every_file(legacy):
    files = _files(legacy["root"])
    done = _apply(om.preview("local", "alice"))
    assert _owner(legacy["dataset_id"]) == legacy["user_id"] and _files(legacy["root"]) == files
    assert [h["migration_id"] for h in om.history()] == [done["migration_id"]]
    assert om.rollback(done["migration_id"])["restored"] == 1
    assert _owner(legacy["dataset_id"]) == "local" and _files(legacy["root"]) == files
    assert om.history()[0]["rolled_back_at"]
    with pytest.raises(om.MigrationError):
        om.rollback(done["migration_id"])


@pytest.mark.parametrize("override", [{"plan_id": "0" * 16}, {"confirm_username": "Alice "}])
def test_apply_refuses_unverified_mapping(legacy, override):
    args = {"source": "local", "username": "alice", "confirm_username": "alice",
            "plan_id": om.preview("local", "alice")["plan_id"], **override}
    with pytest.raises(om.MigrationError):
        om.apply(**args)
    assert _owner(legacy["dataset_id"]) == "local"


def test_real_account_data_and_unknown_targets_are_refused(legacy):
    for source, target in ((legacy["user_id"], "alice"), ("local", "nobody")):
        with pytest.raises(om.MigrationError):
            om.preview(source, target)


def test_conflicts_need_explicit_acceptance(legacy):
    token = set_current_owner_id(legacy["user_id"])
    SessionStore().create("old.csv", pd.DataFrame({"a": [9]}))
    reset_current_owner_id(token)
    plan = om.preview("local", "alice")
    assert plan["conflicts"][0]["reason"] == "same filename"
    with pytest.raises(om.MigrationError):
        _apply(plan)
    assert _apply(plan, accept_conflicts=True)["datasets"] == 1


def test_missing_version_file_blocks_migration(legacy):
    (legacy["root"] / "versions" / legacy["dataset_id"] / "v1.pkl").unlink()
    plan = om.preview("local", "alice")
    assert plan["problems"]
    with pytest.raises(om.MigrationError):
        _apply(plan)


def test_unknown_dataset_selection_is_refused(legacy):
    with pytest.raises(om.MigrationError):
        om.preview("local", "alice", [str(uuid.uuid4())])
