import json

from app.core.data_privacy import sanitize_external_messages
from app.engines.cloudflare_client import build_payload


def test_external_provider_payload_removes_raw_samples_and_outlier_points():
    tool_result = {
        "column": "salary",
        "sample_values": ["private-sample"],
        "mean": 70_000,
        "points": [{"row_index": 4, "value": 9_000_000}],
        "total_outliers": 1,
    }
    payload = build_payload([
        {"role": "tool", "content": json.dumps(tool_result)},
    ])
    content = payload["messages"][0]["content"]
    assert "private-sample" not in content
    assert "row_index" not in content and "9000000" not in content
    assert "[sensitive column]" in content
    assert '"mean": 70000' in content
    assert '"total_outliers": 1' in content


def test_external_provider_redacts_sensitive_groups_and_direct_identifiers():
    messages = sanitize_external_messages([
        {"role": "user", "content": "Check alice@example.com and 555-123-4567"},
        {"role": "tool", "content": json.dumps({
            "group_by": ["customer_name", "region"],
            "groups": [{"group": {"customer_name": "Private Person", "region": "West"}, "sum": 42}],
        })},
    ])
    joined = json.dumps(messages)
    assert "alice@example.com" not in joined
    assert "555-123-4567" not in joined
    assert "Private Person" not in joined
    # Tool content remains a JSON string inside the message envelope, so inspect
    # the decoded tool payload instead of looking for unescaped nested quotes.
    sanitized_tool = json.loads(messages[1]["content"])
    assert sanitized_tool["groups"][0]["group"]["region"] == "West"
    assert sanitized_tool["groups"][0]["sum"] == 42


def test_configured_sensitive_columns_are_masked(monkeypatch):
    monkeypatch.setenv("SG_INSIGHT_AI_REDACT_COLUMNS", "internal_metric,Secret Label")
    result = sanitize_external_messages([
        {"role": "tool", "content": json.dumps({"column_names": ["internal_metric", "region"]})},
    ])
    assert "internal_metric" not in result[0]["content"]
    assert "region" in result[0]["content"]


def test_external_provider_redacts_sensitive_tool_call_arguments():
    result = sanitize_external_messages([{
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "get_column_stats", "arguments": {"column": "patient_name"}}}],
    }])
    assert result[0]["tool_calls"][0]["function"]["arguments"]["column"] == "[sensitive column]"
