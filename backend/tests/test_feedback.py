"""HTTP-level access control for the feedback router."""
import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.request_identity import current_owner_id, set_current_owner_id  # noqa: E402
from app.routers import feedback  # noqa: E402

REPORT = {"title": "Chart is blank", "description": "The pie chart does not show."}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(feedback, "auth_enabled", lambda: True)
    monkeypatch.setenv("SG_INSIGHT_ADMIN_USER_IDS", "admin-id")
    app = FastAPI()
    app.include_router(feedback.router)

    @app.middleware("http")
    async def identity(request, call_next):
        set_current_owner_id(request.headers.get("x-test-user", "user-a"))
        return await call_next(request)

    previous = current_owner_id()
    yield TestClient(app)
    set_current_owner_id(previous)


def test_normal_users_cannot_read_or_change_reports(client):
    report_id = client.post("/api/feedback", data=REPORT).json()["id"]
    for user in ("user-a", "user-b"):
        headers = {"x-test-user": user}
        assert client.get("/api/feedback/admin", headers=headers).status_code == 404
        assert client.patch(f"/api/feedback/admin/{report_id}", json={"status": "closed"}, headers=headers).status_code == 404


def test_admin_sees_and_updates(client):
    report_id = client.post("/api/feedback", data=REPORT).json()["id"]
    admin = {"x-test-user": "admin-id"}
    assert client.patch(f"/api/feedback/admin/{report_id}", json={"note": "seen"}, headers=admin).status_code == 200
    assert any(r["id"] == report_id and "seen" in r["notes"]
               for r in client.get("/api/feedback/admin", headers=admin).json()["reports"])


def test_non_image_screenshot_is_rejected(client):
    bad = client.post("/api/feedback", data=REPORT, files={"screenshot": ("x.png", b"a,b\n1,2", "image/png")})
    assert bad.status_code == 400
