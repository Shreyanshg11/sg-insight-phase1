"""Synthetic dataset shared by the recommendation tests and the UI end-to-end runners.
Deliberately depends only on numpy and pandas (no pytest, no app imports) so a runner can import it."""
import numpy as np
import pandas as pd


def make_df(extra_missing=False, drop_dupes=False):
    """Yields every recommendation type: duplicates, missing values (qty), outlier (price),
    case/whitespace variants (region) and a fuzzy spelling group (shade)."""
    rng = np.random.default_rng(0)
    n = 80
    df = pd.DataFrame({
        "price": np.round(rng.normal(50, 5, n), 2),
        "qty": rng.integers(1, 20, n).astype(float),
        "region": ["North"] * 30 + ["north "] * 10 + ["South"] * 40,
        "shade": ["Colour"] * 10 + ["Color"] * 50 + ["Blue"] * 20,
    })
    df.loc[3, "price"] = 5000.0
    df.loc[[5, 6, 7, 8, 9], "qty"] = np.nan
    if extra_missing:
        df.loc[[10, 11, 12, 13], "price"] = np.nan
    if not drop_dupes:
        df = pd.concat([df, df.iloc[:2]], ignore_index=True)
    return df
