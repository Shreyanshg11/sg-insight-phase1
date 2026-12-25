"""Deterministic, read-only answers computed from the real DataFrame.

Used by Copilot so that minimum/maximum/average/sum/count and row-level lookups are never produced (or "recalled") by
the language model. Every function returns exact values from `df` together with the identifier columns that tie a
value back to its record, and states how many rows were excluded for missing values. Nothing here mutates `df`.
"""
import re

import numpy as np
import pandas as pd

from app.core.identifiers import identifier_columns, is_identifier_column

MAX_ROWS_RETURNED = 200
MAX_TIES_REPORTED = 20
OPERATIONS = ("min", "max", "mean", "median", "sum", "count")


def native(value):
    """numpy/pandas scalar -> plain JSON-safe Python value (ints stay ints; NaN -> None)."""
    if value is None:
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
        return int(value) if value.is_integer() and abs(value) < 1e15 else value
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return value if isinstance(value, (int, str, bool)) else str(value)


def resolve_column(df: pd.DataFrame, text: str):
    """Exact name, else case/space/underscore-insensitive match. None when absent or ambiguous."""
    if text in df.columns:
        return text
    norm = lambda v: re.sub(r"[\s_\-]+", "", str(v)).lower()
    hits = [c for c in df.columns if norm(c) == norm(text)]
    return hits[0] if len(hits) == 1 else None


def _numeric(df, column):
    series = df[column]
    if not pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
        raise ValueError(f"'{column}' is not a numeric column.")
    return pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan)


def record_labels(df: pd.DataFrame, exclude=()) -> list:
    """Identifier columns used to label records in answers (never the measure itself)."""
    return [c for c in identifier_columns(df) if c not in exclude][:3]


def column_aggregate(df: pd.DataFrame, column: str, operation: str) -> dict:
    """min/max/mean/median/sum/count over a column, computed from the data, with the record(s) behind min/max."""
    operation = str(operation).strip().lower()
    if operation not in OPERATIONS:
        raise ValueError(f"Unsupported operation '{operation}'. Supported: {', '.join(OPERATIONS)}.")
    if column not in df.columns:
        raise ValueError(f"No column named '{column}' in this dataset.")
    total = int(len(df))
    if operation == "count":
        non_missing = int(df[column].notna().sum())
        return {"column": column, "operation": "count", "value": non_missing, "rows_total": total,
                "rows_used": non_missing, "rows_excluded_missing": total - non_missing}
    values = _numeric(df, column)
    valid = values.dropna()
    result = {"column": column, "operation": operation, "rows_total": total, "rows_used": int(len(valid)),
              "rows_excluded_missing": total - int(len(valid)), "records": [], "ties": 0}
    if valid.empty:
        result["value"] = None
        result["note"] = "No non-missing numeric values."
        return result
    if operation in ("min", "max"):
        target = valid.min() if operation == "min" else valid.max()
        hit = valid[valid == target].index
        labels = record_labels(df, exclude={column})
        result["ties"] = int(len(hit))
        for idx in list(hit)[:MAX_TIES_REPORTED]:
            record = {c: native(df.at[idx, c]) for c in labels}
            record["row_number"] = int(df.index.get_loc(idx)) + 1
            result["records"].append(record)
        result["value"] = native(target)
        result["identifier_columns"] = labels
    else:
        stat = {"mean": valid.mean, "median": valid.median, "sum": valid.sum}[operation]()
        result["value"] = native(round(float(stat), 6))
    return result


def _apply_filters(df: pd.DataFrame, filters):
    mask = pd.Series(True, index=df.index)
    for f in filters or []:
        col = resolve_column(df, f.get("column", ""))
        if col is None:
            raise ValueError(f"No column named '{f.get('column')}' in this dataset.")
        op, value = str(f.get("op", "eq")).lower(), f.get("value")
        s = df[col]
        if op == "is_missing":
            mask &= s.isna()
        elif op == "not_missing":
            mask &= s.notna()
        elif op in ("eq", "ne"):
            if pd.api.types.is_numeric_dtype(s):
                hit = pd.to_numeric(s, errors="coerce") == float(value)
            else:
                hit = s.astype(str).str.strip().str.casefold() == str(value).strip().casefold()
            mask &= hit if op == "eq" else ~hit & s.notna()
        elif op in ("gt", "gte", "lt", "lte"):
            num = pd.to_numeric(s, errors="coerce")
            v = float(value)
            mask &= {"gt": num > v, "gte": num >= v, "lt": num < v, "lte": num <= v}[op]
        else:
            raise ValueError(f"Unsupported filter operator '{op}'.")
    return df[mask]


def query_rows(df: pd.DataFrame, columns=None, filters=None, sort_by=None, descending=False, limit=None) -> dict:
    """Row-level retrieval. Always includes the record-identifier columns so every value maps to its record, returns
    ALL matching rows up to MAX_ROWS_RETURNED, and states total/returned/truncated honestly."""
    wanted = []
    for c in (columns or list(df.columns)[:8]):
        col = resolve_column(df, c)
        if col is None:
            raise ValueError(f"No column named '{c}' in this dataset.")
        wanted.append(col)
    labels = [c for c in record_labels(df) if c not in wanted]
    frame = _apply_filters(df, filters)
    if sort_by:
        sort_col = resolve_column(df, sort_by)
        if sort_col is None:
            raise ValueError(f"No column named '{sort_by}' in this dataset.")
        frame = frame.sort_values(sort_col, ascending=not descending, kind="mergesort", na_position="last")
    total = int(len(frame))
    cap = MAX_ROWS_RETURNED if not limit else max(1, min(int(limit), MAX_ROWS_RETURNED))
    shown = frame.head(cap)
    cols = labels + wanted
    rows = [{c: native(shown.at[idx, c]) for c in cols} | {"row_number": int(df.index.get_loc(idx)) + 1}
            for idx in shown.index]
    return {"columns": cols, "identifier_columns": labels, "rows": rows, "rows_total_in_dataset": int(len(df)),
            "rows_matching": total, "rows_returned": len(rows), "truncated": total > len(rows)}
