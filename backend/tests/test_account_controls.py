"""Password reset, account disable, audit log and category-label warnings. Temporary storage only."""
import pandas as pd
import pytest

from app.core import audit, auth, persistence
from app.engines.warnings_engine import generate_warnings


@pytest.fixture
def account(monkeypatch, tmp_path):
    monkeypatch.delenv("SG_INSIGHT_AUTH_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "account-test-signing-key-at-least-32-bytes")
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()
    return persistence.create_user("alice", auth.hash_password("First-password-2026!"))["user_id"]


def test_password_reset_ends_existing_sessions(account):
    old = auth._make_session(account)
    assert auth.authenticated_user_id(old) == account
    assert persistence.set_user_password("alice", auth.hash_password("Second-password-2026!")) == account
    assert auth.authenticated_user_id(old) is None
    assert auth.authenticated_user_id(auth._make_session(account)) == account


def test_disabled_account_loses_access_and_can_be_restored(account):
    token = auth._make_session(account)
    persistence.set_user_active("alice", False)
    assert auth.authenticated_user_id(token) is None
    persistence.set_user_active("alice", True)
    assert auth.authenticated_user_id(token) == account


def test_unknown_account_is_not_created(account):
    assert persistence.set_user_password("nobody", auth.hash_password("Second-password-2026!")) is None
    assert persistence.set_user_active("nobody", False) is None
    assert [u["username"] for u in persistence.list_users()] == ["alice"]


def test_audit_events_are_stored_newest_first(account):
    audit.record("login", account)
    audit.record("logout", account)
    assert [e["event"] for e in audit.recent()] == ["logout", "login"]


def test_category_labels_differing_only_by_case_are_reported_not_merged():
    df = pd.DataFrame({"category": ["Electronics", "electronics", "Electronics ", "Books"], "n": [1, 2, 3, 4]})
    found = [w for w in generate_warnings(df) if w.title == "Inconsistent category labels"]
    assert len(found) == 1 and found[0].affected_columns == ["category"]
    assert list(df["category"])[:2] == ["Electronics", "electronics"]
