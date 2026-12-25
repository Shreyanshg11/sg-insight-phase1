"""Tolerant, unambiguous clean-up of model-supplied tool arguments."""
import json

_SINGLE = ("column", "value_column", "sort_by")
_LISTS = ("columns", "group_by")


def match_column(df, name):
    """The exact column, else the only case/space-insensitive match, else the input unchanged."""
    if not isinstance(name, str) or name in df.columns:
        return name
    wanted = " ".join(name.split()).casefold()
    close = [c for c in df.columns if " ".join(str(c).split()).casefold() == wanted]
    return close[0] if len(close) == 1 else name


def normalize_arguments(raw, df):
    """A dict with nulls removed and column names resolved, or None when the arguments are unusable."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    args = {k: v for k, v in raw.items() if v is not None}
    for key in _SINGLE:
        if key in args:
            if not isinstance(args[key], str):
                return None
            args[key] = match_column(df, args[key])
    for key in _LISTS:
        if isinstance(args.get(key), list):
            args[key] = [match_column(df, c) for c in args[key]]
        elif key in args:
            args[key] = match_column(df, args[key])
    if isinstance(args.get("filters"), list):
        args["filters"] = [dict(f, column=match_column(df, f["column"])) if isinstance(f, dict) and "column" in f else f
                           for f in args["filters"]]
    return args
