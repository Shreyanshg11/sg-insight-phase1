"""Strict CSS allow-list sanitizer: malicious CSS is dropped, the bundled reports' CSS is preserved. No third-party deps."""
import re
from pathlib import Path

import pytest

from app.core.report_css import sanitize_css

REPORTS = sorted((Path(__file__).resolve().parents[1] / "app" / "sample_data" / "example_reports").glob("*.html"))


def _style_blocks(html: str) -> str:
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S | re.I))


def _declarations(css: str) -> set:
    out = set()
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", " ", css, flags=re.S)):
        for declaration in body.split(";"):
            if ":" in declaration:
                prop, value = declaration.split(":", 1)
                out.add((re.sub(r"\s+", " ", selector.strip()), prop.strip().lower(), re.sub(r"\s+", " ", value.strip())))
    return out


def test_three_bundled_reports_are_present():
    assert [p.stem for p in REPORTS] == ["employee_attrition", "retail_sales", "website_traffic"]


@pytest.mark.parametrize("report", REPORTS, ids=lambda p: p.stem)
def test_every_declaration_of_a_bundled_report_survives(report):
    css = _style_blocks(report.read_text(encoding="utf-8"))
    before, after = _declarations(css), _declarations(sanitize_css(css))
    assert before and before == after


@pytest.mark.parametrize("payload", [
    "body{background:url(javascript:alert(1))}",
    "body{background:url('https://evil.example/x.png')}",
    "body{background-image:url(data:image/svg+xml;base64,AAAA)}",
    "a{width:expression(alert(1))}",
    "body{behavior:url(x.htc)}",
    "body{-moz-binding:url(x.xml#y)}",
    "@import url(https://evil.example/x.css);body{color:red}",
    "@font-face{font-family:x;src:url(https://evil.example/f.woff)}",
    "@media print{body{color:red}}",
    "@keyframes x{from{color:red}}",
    "input[value^='a']{background:red}",
    "p::before{content:'x';color:red}",
    "p{color:\\72 ed}",
    "p{color:r\\65 d}",
    "p{color:red}</style><script>alert(1)</script>",
    "p{position:fixed;top:0;left:0;width:100%;height:100%}",
    "p{background:var(--x)}",
    "p{color:red;;;}}{{",
    "p{font-family:'x';background:url(x)}",
    "p{display:contents}",
    "p{width:calc(1px+url(x))}",
])
def test_malicious_css_is_dropped(payload):
    out = sanitize_css(payload).lower()
    for needle in ("url", "javascript", "expression", "binding", "behavior", "@", "<", "\\", "position", "var(", "[", "::"):
        assert needle not in out, (payload, out)


def test_safe_declarations_next_to_malicious_ones_are_kept():
    out = sanitize_css("p{color:#123; background:url(x); font-size:12px; position:fixed; margin:0 auto}")
    assert out == "p { color: #123; font-size: 12px; margin: 0 auto; }"


def test_important_is_stripped_not_trusted():
    assert sanitize_css("p{color:red !important}") == "p { color: red; }"


def test_comments_cannot_smuggle_content():
    assert sanitize_css("p{color:/* x */red;/*}*/margin:0}") == "p { color: red; margin: 0; }"
    assert sanitize_css("/* unterminated p{color:red}") == ""


def test_rules_with_any_invalid_selector_are_dropped_entirely():
    assert sanitize_css("p, a[href]{color:red} td{color:blue}") == "td { color: blue; }"


def test_allowed_pseudo_classes_and_functions():
    out = sanitize_css("tr:nth-child(2n+1) td:first-child{background:rgba(0,0,0,.5); width:calc(100% - 2px)}")
    assert "tr:nth-child(2n+1) td:first-child" in out and "rgba(0,0,0,.5)" in out and "calc(100% - 2px)" in out
    assert sanitize_css("p:nth-child(url(x)){color:red}") == ""
    assert sanitize_css("p:not(.a){color:red}") == ""


def test_output_never_contains_a_style_breakout():
    assert "<" not in sanitize_css("p{color:red} </style> q{color:blue}")
    assert sanitize_css(None) == "" and sanitize_css("") == ""
