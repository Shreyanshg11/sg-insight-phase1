"""Identical-file detection over HTTP."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def test_identical_upload_is_reported_only_when_the_client_asks():
    client = TestClient(app)
    payload = {"file": ("dup.csv", b"dup_check,n\nonly-here,1\n", "text/csv")}
    first = client.post("/api/dataset/upload", files=payload, data={"allow_duplicate": "false"})
    assert first.status_code == 200
    again = client.post("/api/dataset/upload", files=payload, data={"allow_duplicate": "false"})
    assert again.status_code == 409 and again.json()["detail"]["dataset_id"] == first.json()["dataset_id"]
    assert client.post("/api/dataset/upload", files=payload).status_code == 200
