import logging
import re

import pytest

from app.core import audit, persistence
from app.engines.ai_engine import _check_grounding, _strip_markdown_fences
from app.engines.report_engine import _svg_pie_chart, _svg_scatter_plot


def test_scatter_plot_returns_svg_with_every_point():
    points = [{"x": 1, "y": 2, "is_outlier": False}, {"x": 3, "y": 9, "is_outlier": True}]
    svg = _svg_scatter_plot(points, "a<b", "c")
    assert svg.startswith("<svg") and svg.endswith("</svg>") and svg.count("<circle") == 2
    assert "a&lt;b" in svg
    assert _svg_pie_chart([{"label": "x", "count": 1, "pct": 100.0}]).endswith("</svg>")


def test_fences_are_removed_without_touching_the_body():
    assert _strip_markdown_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _strip_markdown_fences('```\n{"a": 1}') == '{"a": 1}'
    assert _strip_markdown_fences("x" + " " * 50000 + "y") == "x" + " " * 50000 + "y"


def test_suffixed_numbers_are_still_grounded():
    assert _check_grounding(["about 10.5K rows"], {"rows": 10500}) == []
    assert len(_check_grounding(["about 11K rows"], {"rows": 10500})) == 1


def test_audit_log_cannot_be_forged(monkeypatch, caplog):
    def unavailable():
        raise OSError("no database")

    monkeypatch.setattr(persistence, "_connect", unavailable)
    with caplog.at_level(logging.INFO, logger="sg_insight.audit"):
        audit.record("login", "eve\r\naudit event=login user=admin", "t\u2028x")
    first = caplog.records[0].getMessage()
    assert len(first.splitlines()) == 1 and "eve\\r\\naudit" in first


def test_plain_numbers_without_suffix_are_grounded():
    assert _check_grounding(["402 rows, 18.66%"], {"rows": 402, "pct": 18.66}) == []
    assert len(_check_grounding(["403 rows"], {"rows": 402})) == 1


def test_audit_log_escapes_tabs_and_control_characters():
    cleaned = audit._log_safe("a\tb\x00c\x1bd\x85e\u2029f")
    assert cleaned.isprintable() and len(cleaned.splitlines()) == 1


@pytest.mark.parametrize("text", [
    "Age is not an outlier, but Income has outliers.",
    "No outliers in Age; however Income shows outliers",
    "Age is fine while Income has an outlier",
    "butter and whileaway stay whole",
])
def test_clause_split_matches_previous_behaviour(text):
    old = r"(?<=[.!?;])\s+|\n+|,?\s+\b(?:but|while|whereas|although|however)\b"
    new = r"(?<=[.!?;])\s+|\n+|(?:,|(?<![\s,]))\s+(?:but|while|whereas|although|however)\b"
    assert re.split(new, text) == re.split(old, text)
