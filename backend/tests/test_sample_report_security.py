import asyncio

import pytest
from fastapi import HTTPException

from app.routers import samples


def test_all_bundled_example_reports_keep_html_and_css():
    for sample_id in samples.SAMPLES_BY_ID:
        response = asyncio.run(samples.example_report(sample_id))
        assert response.status_code == 200
        assert "<html" in response.body.decode("utf-8").lower()
        assert "<style>" in response.body.decode("utf-8").lower()
        assert "sandbox" in response.headers["content-security-policy"]


def test_example_report_response_has_security_headers(tmp_path, monkeypatch):
    sample_id = next(iter(samples.SAMPLES_BY_ID))
    report = tmp_path / "malicious.html"
    report.write_text(
        '<html><head><style>body{color:black}</style></head>'
        '<body><script>alert(1)</script>'
        '<img src=x onerror=alert(2)>'
        '<a href="javascript:alert(3)">click</a></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setattr(samples, "get_example_report_path", lambda _: report)

    response = asyncio.run(samples.example_report(sample_id))

    assert response.status_code == 200
    body = response.body.decode("utf-8").lower()
    assert "<script" not in body
    assert "onerror" not in body
    assert "javascript:" not in body
    assert "alert(" not in body
    assert "click" in body
    assert "color: black" in body
    csp = response.headers["content-security-policy"]
    assert "sandbox" in csp
    assert "default-src 'none'" in csp
    assert "style-src 'unsafe-inline'" in csp
    assert "allow-scripts" not in csp
    assert "allow-same-origin" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_unknown_sample_report_returns_404():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(samples.example_report("__unknown_sample__"))
    assert exc.value.status_code == 404


def test_missing_example_report_returns_404(tmp_path, monkeypatch):
    sample_id = next(iter(samples.SAMPLES_BY_ID))
    monkeypatch.setattr(
        samples, "get_example_report_path",
        lambda _: tmp_path / "missing.html",
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(samples.example_report(sample_id))
    assert exc.value.status_code == 404