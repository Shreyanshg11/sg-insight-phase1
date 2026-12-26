"""
Dataset Versioning engine (#10).

Rows are aligned by a STABLE RECORD KEY whenever one exists (an identifier column such as Order_ID that is unique and
complete in both versions), so deleting or de-duplicating rows can never make row N of one version be compared with a
different record of the other. Datasets without a usable key are handled conservatively:

* same row count  -> positional comparison (cleaning steps that keep every row, e.g. imputation, preserve order);
* different count -> rows are matched as whole-row multisets to report exactly how many rows were removed/added, and
  cell-level changes are NOT guessed, because no safe row alignment exists.
"""
import pandas as pd
import numpy as np
from app.core.identifiers import is_identifier_column


def _safe(v):
    """Converts a single cell value to a JSON-safe native Python type."""
    if pd.isna(v):
        return None
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        return float(v)
    return v


def _find_key(df_a: pd.DataFrame, df_b: pd.DataFrame, requested=None):
    """First column present in both versions that is an identifier AND unique/complete in both; else None."""
    candidates = [requested] if requested else [c for c in df_a.columns if c in set(df_b.columns)]
    for col in candidates:
        if col not in df_a.columns or col not in df_b.columns:
            continue
        a, b = df_a[col], df_b[col]
        if a.isna().any() or b.isna().any() or a.duplicated().any() or b.duplicated().any():
            continue
        if requested or is_identifier_column(a, col) or is_identifier_column(b, col):
            return col
    return None


def _row_signatures(df: pd.DataFrame, columns: list) -> pd.Series:
    if not columns:
        return pd.Series(np.zeros(len(df), dtype="uint64"), index=df.index)
    # String-normalised so an int->float dtype change with equal values is not mistaken for a different row.
    norm = df[columns].apply(lambda c: c.astype(float) if pd.api.types.is_numeric_dtype(c) and not pd.api.types.is_bool_dtype(c) else c)
    return pd.util.hash_pandas_object(norm.astype(str), index=False)


def _changed_mask(a_vals: pd.Series, b_vals: pd.Series) -> pd.Series:
    both_na = a_vals.isna() & b_vals.isna()
    # Compare as strings to sidestep dtype-mismatch edge cases (int64 vs float64 after imputation).
    return ~(both_na | (a_vals.astype(str).to_numpy() == b_vals.astype(str).to_numpy()))


def compare_versions(df_a: pd.DataFrame, df_b: pd.DataFrame, max_columns_detailed: int = 30,
                     max_samples_per_column: int = 3, key_column: str | None = None) -> dict:
    cols_a, cols_b = set(df_a.columns), set(df_b.columns)
    columns_added = sorted(cols_b - cols_a)
    columns_removed = sorted(cols_a - cols_b)
    common_columns = [c for c in df_a.columns if c in cols_b]

    key = _find_key(df_a, df_b, key_column)
    rows_only_in_a = rows_only_in_b = None
    column_changes = []

    if key is not None:
        a = df_a.reset_index(drop=True).assign(__pos=np.arange(len(df_a))).set_index(key, drop=False)
        b = df_b.reset_index(drop=True).set_index(key, drop=False)
        shared = a.index.intersection(b.index, sort=False)
        rows_only_in_a, rows_only_in_b = int(len(a) - len(shared)), int(len(b) - len(shared))
        a_al, b_al = a.loc[shared], b.loc[shared]
        compared, alignment = int(len(shared)), f"key:{key}"
        note = (f"Rows were matched by the stable key '{key}', so removed or de-duplicated rows cannot shift the "
                "comparison onto a different record.")
        positions = a_al["__pos"].to_numpy()
        key_values = list(shared)
    else:
        if len(df_a) == len(df_b):
            a_al, b_al = df_a.reset_index(drop=True), df_b.reset_index(drop=True)
            compared, alignment = len(df_a), "positional"
            note = ("No unique identifier column is shared by both versions, so rows were compared by position. "
                    "This is reliable here because both versions have the same number of rows.")
        else:
            a_al = b_al = None
            compared, alignment = 0, "none"
            sig_a, sig_b = _row_signatures(df_a, common_columns), _row_signatures(df_b, common_columns)
            ca, cb = sig_a.value_counts(), sig_b.value_counts()
            rows_only_in_a = int((ca.sub(cb, fill_value=0).clip(lower=0)).sum())
            rows_only_in_b = int((cb.sub(ca, fill_value=0).clip(lower=0)).sum())
            note = ("No unique identifier column is shared by both versions and the row counts differ, so no safe "
                    "row-by-row alignment exists. Cell-level changes are not reported; rows were compared as whole-row "
                    "sets to count what was removed or added.")
        positions = np.arange(compared)
        key_values = None

    if a_al is not None:
        for col in common_columns[:max_columns_detailed]:
            if col == key:
                continue
            mask = _changed_mask(a_al[col].reset_index(drop=True), b_al[col].reset_index(drop=True)).to_numpy()
            changed = int(mask.sum())
            if changed:
                a_vals, b_vals = a_al[col].reset_index(drop=True), b_al[col].reset_index(drop=True)
                idx = np.flatnonzero(mask)[:max_samples_per_column]
                samples = []
                for i in idx:
                    sample = {"row": int(positions[i]), "before": _safe(a_vals.iloc[i]), "after": _safe(b_vals.iloc[i])}
                    if key_values is not None:
                        sample["key"] = _safe(key_values[i])
                    samples.append(sample)
                column_changes.append({"column": col, "cells_changed": changed, "samples": samples})

    return {
        "rows_a": len(df_a), "rows_b": len(df_b), "row_delta": len(df_b) - len(df_a),
        "columns_a": len(df_a.columns), "columns_b": len(df_b.columns),
        "columns_added": columns_added, "columns_removed": columns_removed,
        "column_changes": column_changes,
        "compared_rows": int(compared),
        "alignment": alignment, "key_column": key,
        "rows_only_in_a": rows_only_in_a, "rows_only_in_b": rows_only_in_b,
        "note": note,
    }
