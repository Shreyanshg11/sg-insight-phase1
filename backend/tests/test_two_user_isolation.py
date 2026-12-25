"""Two independent owners against the real session store and persistence layer."""
import pandas as pd
import pytest

from app.core import persistence
from app.core.request_identity import current_owner_id, set_current_owner_id
from app.core.session_store import SessionStore

ALICE, BOB = "owner-alice", "owner-bob"


@pytest.fixture
def two_users():
    previous = current_owner_id()
    persistence.init_db()
    persistence.ensure_schema()
    set_current_owner_id(ALICE)
    store = SessionStore()
    session = store.create("salaries.csv", pd.DataFrame({"Name": ["a"], "Salary": [1]}))
    persistence.set_content_hash(session.dataset_id, ALICE, "h-" + session.dataset_id)
    yield store, session.dataset_id
    set_current_owner_id(ALICE)
    store.delete(session.dataset_id)
    set_current_owner_id(previous)


def test_other_user_cannot_read_cached_or_reloaded_dataset(two_users):
    store, dataset_id = two_users
    set_current_owner_id(BOB)
    assert store.get(dataset_id) is None
    assert SessionStore().get(dataset_id) is None


def test_other_user_cannot_list_match_or_delete(two_users):
    store, dataset_id = two_users
    set_current_owner_id(BOB)
    assert dataset_id not in [s["dataset_id"] for s in persistence.list_sessions(BOB)]
    assert persistence.find_by_content_hash(BOB, "h-" + dataset_id) is None
    assert store.delete(dataset_id) is False
    set_current_owner_id(ALICE)
    assert SessionStore().get(dataset_id) is not None


def test_owner_reopens_after_restart_and_same_file_is_found(two_users):
    _, dataset_id = two_users
    reopened = SessionStore().get(dataset_id)
    assert reopened.current.to_dict("records") == [{"Name": "a", "Salary": 1}]
    assert persistence.find_by_content_hash(ALICE, "h-" + dataset_id) == dataset_id
