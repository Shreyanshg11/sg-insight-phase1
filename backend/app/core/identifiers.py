"""Shared identifier-column detection.

Identifier columns (Order_ID, CustomerID, row keys...) label records; they are not analytical measures. Charts,
correlations and Copilot aggregates must not treat them as quantities, while Copilot row-level answers must always
show them so a value can be mapped back to the record it belongs to.
"""
import re

import numpy as np
import pandas as pd

# order_id, OrderID, Order ID, order-id, id, ID, uuid, guid, key, index, row_id, record_no ...
_ID_NAME = re.compile(
    r"(?:^|[^a-z0-9])(?:id|uuid|guid|key|index|idx)$"      # snake/space/dash separated suffix
    r"|[a-z0-9](?:ID|Id)$"                                  # camelCase suffix: OrderID, customerId
    r"|^(?:id|uuid|guid|key|index|idx)$"
    r"|(?:^|[^a-z0-9])(?:no|num|number|code)$",             # record_no, invoice_number
    re.IGNORECASE,
)
_CAMEL = re.compile(r"[a-z0-9](?:ID|Id)$")


def name_looks_like_identifier(name) -> bool:
    text = str(name).strip()
    if _CAMEL.search(text):
        return True
    # separator-based / whole-word forms are case-insensitive; a lowercase run such as "paid" or "valid" must not match
    return bool(re.search(r"(?:^|[^A-Za-z0-9])(?:id|uuid|guid|key|index|idx)$", text, re.IGNORECASE)
                or re.fullmatch(r"(?:id|uuid|guid|key|index|idx)", text, re.IGNORECASE)
                or re.search(r"(?:^|[^A-Za-z0-9])(?:no|num|number)$", text, re.IGNORECASE))


def is_identifier_column(series: pd.Series, name=None) -> bool:
    """True for a record identifier: an ID-like name, or an all-distinct whole-number/text column of useful size.

    A continuous measurement (fractional values) is never an identifier just because it is mostly unique.
    """
    name = series.name if name is None else name
    if name_looks_like_identifier(name):
        return True
    non_null = series.dropna()
    n = len(non_null)
    if n < 20 or non_null.nunique() != n:
        return False
    if pd.api.types.is_bool_dtype(series):
        return False
    if pd.api.types.is_numeric_dtype(series):
        return bool(np.allclose(non_null.astype(float), non_null.astype(float).round()))
    return True


def identifier_columns(df: pd.DataFrame) -> list:
    return [c for c in df.columns if is_identifier_column(df[c], c)]


def measure_columns(df: pd.DataFrame) -> list:
    """Numeric analytical columns: numeric dtype, not boolean, not an identifier."""
    return [c for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
            and not is_identifier_column(df[c], c)]
