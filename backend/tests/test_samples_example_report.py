"""Example-report endpoint: trusted fixed lookup, HTML response, endpoint-specific security headers."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sample_data.registry import SAMPLES

client = TestClient(app, raise_server_exceptions=False)
CSP = "default-src 'none'; style-src 'unsafe-inline'"


@pytest.mark.parametrize("sample_id", [s["id"] for s in SAMPLES])
def test_known_sample_returns_html_with_csp_and_nosniff(sample_id):
    r = client.get(f"/api/dataset/samples/{sample_id}/example-report")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.text.lstrip().lower().startswith("<!doctype html>")


def test_unknown_sample_returns_404_without_the_security_headers():
    r = client.get("/api/dataset/samples/does_not_exist/example-report")
    assert r.status_code == 404
    assert "content-security-policy" not in r.headers          # headers are scoped to the report response only


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "..%2f..%2fetc%2fpasswd", "retail_sales/../x", "%00",
                                    "RETAIL_SALES", "retail_sales%20", "x" * 300])
def test_traversal_style_ids_never_return_a_report(bad_id):
    r = client.get(f"/api/dataset/samples/{bad_id}/example-report")
    assert r.status_code in (404, 405, 422)
    assert "<html" not in r.text.lower()


def test_csp_is_not_added_to_other_sample_endpoints():
    assert "content-security-policy" not in client.get("/api/dataset/samples").headers
