"""Minimize dataset-derived content sent to external inference providers."""
import json
import os
import re
from typing import Any

_SENSITIVE_COLUMN = re.compile(
    r"(?:^|[^a-z0-9])(?:name|first_name|last_name|full_name|email|e_mail|phone|mobile|address|"
    r"ssn|social_security|tax_id|passport|birth|dob|patient|diagnosis|medical|health|"
    r"salary|compensation|customer|client|employee|student|member|user|age|gender|ethnicity|race|religion|"
    r"disability|account_number|card_number)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s().-]*){10,15}(?!\d)")
_OMIT_KEYS = {"sample_values", "points", "raw_rows", "rows_preview", "preview_rows", "individual_values"}
_SENSITIVE_VALUE_KEYS = {"top_values", "most_common_values", "unique_values", "distinct_values", "categories"}


def _custom_redacted_columns() -> set[str]:
    return {name.strip().casefold() for name in os.getenv("SG_INSIGHT_AI_REDACT_COLUMNS", "").split(",") if name.strip()}


def is_sensitive_column(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    return bool(_SENSITIVE_COLUMN.search(name)) or name.strip().casefold() in _custom_redacted_columns()


def _redact_text(value: str) -> str:
    return _PHONE.sub("[redacted phone]", _SSN.sub("[redacted identifier]", _EMAIL.sub("[redacted email]", value)))


def _sanitize_value(value: Any, sensitive_groups: set[str] | None = None) -> Any:
    sensitive_groups = sensitive_groups or set()
    if isinstance(value, list):
        return [_sanitize_value(item, sensitive_groups) for item in value]
    if isinstance(value, dict):
        local_groups = set(sensitive_groups)
        local_sensitive = any(is_sensitive_column(value.get(key)) for key in ("column", "value_column", "source_column"))
        grouped_by = value.get("group_by")
        if isinstance(grouped_by, list):
            local_groups.update(str(column).casefold() for column in grouped_by if is_sensitive_column(column))
        result = {}
        for key, item in value.items():
            normalized = str(key).casefold()
            if normalized in _OMIT_KEYS:
                continue
            if local_sensitive and normalized in _SENSITIVE_VALUE_KEYS:
                continue
            if normalized in {"column", "value_column", "source_column"} and is_sensitive_column(item):
                result[key] = "[sensitive column]"
            elif normalized in {"columns", "column_names", "group_by"} and isinstance(item, list):
                result[key] = ["[sensitive column]" if is_sensitive_column(column) else _sanitize_value(column, local_groups)
                               for column in item]
            elif normalized == "group" and isinstance(item, dict):
                result[key] = {("[sensitive group]" if is_sensitive_column(column) else column):
                               ("[redacted]" if str(column).casefold() in local_groups else _sanitize_value(group, local_groups))
                               for column, group in item.items()}
            else:
                result[key] = _sanitize_value(item, local_groups)
        return result
    if isinstance(value, str):
        return _redact_text(value)
    return value


def sanitize_external_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove raw samples/outlier rows and mask obvious PII before third-party inference."""
    sanitized = []
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        item = dict(message)
        if isinstance(item.get("tool_calls"), list):
            item["tool_calls"] = _sanitize_value(item["tool_calls"])
        content = item.get("content")
        if isinstance(content, str):
            try:
                decoded = json.loads(content)
            except (ValueError, TypeError):
                item["content"] = _redact_text(content)
            else:
                item["content"] = json.dumps(_sanitize_value(decoded), default=str)
        elif content is not None:
            item["content"] = _sanitize_value(content)
        sanitized.append(item)
    return sanitized
