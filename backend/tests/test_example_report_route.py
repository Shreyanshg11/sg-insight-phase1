"""GET /api/dataset/samples/{id}/example-report: sanitized body, existing CSP sandbox kept, 404 handling.
Requires the real FastAPI stack and the nh3 dependency."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import samples as samples_router
from app.sample_data.registry import SAMPLES

client = TestClient(app)
SAMPLE_IDS = [s["id"] for s in SAMPLES]
PAYLOAD = ("<!DOCTYPE html><html><head><title>t</title><style>p{color:red;background:url(javascript:alert(1))}</style></head>"
           "<body><script>alert(1)</script><img src=x onerror=alert(2)><iframe src=//evil></iframe>"
           '<svg onload=alert(3)></svg><form action=//evil><input></form><p onclick="alert(4)" class="ok">safe</p></body></html>')


def _url(sample_id):
    return f"/api/dataset/samples/{sample_id}/example-report"


def test_three_samples_are_registered():
    assert sorted(SAMPLE_IDS) == ["employee_attrition", "retail_sales", "website_traffic"]


@pytest.mark.parametrize("sample_id", SAMPLE_IDS)
def test_bundled_report_is_served_sanitized_with_its_security_headers(sample_id):
    r = client.get(_url(sample_id))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "sandbox" in r.headers["content-security-policy"]          # existing CSP sandbox (kept by this change)
    body = r.text.lower()
    assert "<table" in body and "<h1" in body and "<style>" in body    # report content and styling intact
    for needle in ("<script", "javascript:", "onerror", "onclick", "<iframe", "<svg", "<form", "<object", "<embed"):
        assert needle not in body


def test_unknown_sample_id_returns_404():
    r = client.get(_url("does_not_exist"))
    assert r.status_code == 404 and "does_not_exist" in r.json()["detail"]
    assert client.get(_url("..%2F..%2Fetc%2Fpasswd")).status_code == 404


def test_missing_report_file_returns_404(monkeypatch, tmp_path):
    monkeypatch.setattr(samples_router, "get_example_report_path", lambda _sample_id: tmp_path / "missing.html")
    r = client.get(_url(SAMPLE_IDS[0]))
    assert r.status_code == 404 and "not generated" in r.json()["detail"].lower()


def test_a_tampered_report_file_is_sanitized_before_it_is_returned(monkeypatch, tmp_path):
    tampered = tmp_path / "report.html"
    tampered.write_text(PAYLOAD, encoding="utf-8")
    monkeypatch.setattr(samples_router, "get_example_report_path", lambda _sample_id: tampered)
    r = client.get(_url(SAMPLE_IDS[0]))
    assert r.status_code == 200 and "sandbox" in r.headers["content-security-policy"]
    body = r.text.lower()
    for needle in ("<script", "alert(", "javascript:", "onerror", "onclick", "<iframe", "<svg", "<form", "<img", "url("):
        assert needle not in body
    assert '<p class="ok">safe</p>' in r.text and "color: red" in r.text


def test_the_sanitizer_is_what_produces_the_response_body(monkeypatch, tmp_path):
    source = tmp_path / "report.html"
    source.write_text("<p>raw</p>", encoding="utf-8")
    monkeypatch.setattr(samples_router, "get_example_report_path", lambda _sample_id: source)
    seen = []
    monkeypatch.setattr(samples_router, "sanitize_report_html", lambda raw: (seen.append(raw), "<p>SANITIZED</p>")[1])
    r = client.get(_url(SAMPLE_IDS[0]))
    assert seen == ["<p>raw</p>"] and r.text == "<p>SANITIZED</p>"
