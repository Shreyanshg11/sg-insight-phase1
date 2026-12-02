"""Neutralise spreadsheet formula injection in exported data (CSV/XLSX).

User-supplied text such as ``=HYPERLINK(...)`` or ``@SUM(...)`` becomes a live formula when an export is opened in
Excel/LibreOffice, and openpyxl writes any string starting with ``=`` as a formula. Text cells that could be read as
a formula are prefixed with an apostrophe-style guard (a single quote). Numbers and phone-like text (``+1 555 0100``,
``-12``) are left untouched so legitimate data is not altered."""
import re

import pandas as pd

_RISKY = re.compile(r"^[=@]|^[+-](?![\d\s().,-]*$)|^[\t\r]")


def _guard(value):
    return "'" + value if isinstance(value, str) and _RISKY.match(value) else value


def neutralize_formulas(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with risky text cells and column headers guarded; the input is never modified."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or pd.api.types.is_string_dtype(out[col]):
            out[col] = out[col].map(_guard)
    out.columns = [_guard(c) if isinstance(c, str) else c for c in out.columns]
    return out
