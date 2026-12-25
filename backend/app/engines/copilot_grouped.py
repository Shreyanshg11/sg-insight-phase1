"""Deterministic grouped analysis: outcome counts/percentages within groups, and numeric statistics per outcome.

The requested columns are read from the question and every figure is computed from the active DataFrame, so no model
tool choice (or earlier result) is involved. Anything filtered or ambiguous returns None and keeps the normal path.
"""
import re

import pandas as pd

from app.core.identifiers import identifier_columns
from app.engines.copilot_distribution import MAX_CATEGORIES, _is_categorical, _mentions, _pattern

_UNSUPPORTED = re.compile(r"\b(chart|plot|graph|outliers?|drop|impute|clean|remove|predict|train)\b", re.I)
_FILTER = re.compile(r"\b(where(?! possible)|whose|when|who|those|only (for|in)|excluding|except|among|amongst|greater than|"
                     r"less than|above|below|older than|younger than)\b", re.I)
_ANALYSIS = re.compile(r"%|\b(rates?|percent\w*|proportions?|counts?|breakdown|analy\w*|patterns?|compar\w*|differ\w*|"
                       r"distribution|factors?)\b|\byes\s*(/|or|and)\s*no\b|[\s-]wise\b", re.I)
_STATS = re.compile(r"\b(descriptive|statistic\w*|summary statistics|correlat\w*|relationship)\b", re.I)
# Single aggregations ("average X by Y") already have a verified tool path; leave them to it.
_AGGREGATE = re.compile(r"\b(average|avg|mean|median|sum|min|max|minimum|maximum)\b", re.I)
_SCHEMA = re.compile(r"\b(data ?types?|dtypes?|schema|column names)\b", re.I)
_GROUP_MARKER = re.compile(r"\b(by|within|across|per|for each|in each)\b", re.I)
_NORMALIZE = re.compile(r"(?<!not )(?<!n't )\b(normali[sz]e\w*|case[- ]insensitive\w*|merge (the )?(spelling|case|label)\w*)", re.I)


def _comparison_group(text: str, df) -> tuple[list, str]:
    """'between employees who work overtime and those who do not' compares both groups; it is not a filter.

    Returns the Yes/No columns compared this way and the text with that phrase removed."""
    for c in df.columns:
        values = {str(v).strip().casefold() for v in df[c].dropna().unique()}
        if not values or not values <= {"yes", "no", "true", "false", "0", "1"}:
            continue
        phrase = (r"\bbetween\s+(?:the\s+)?(?:\w+\s+){0,2}?(?:who|that)\s+(?:(?:work|works|do|does|have|has)\s+)?"
                  + _pattern(c) + r"\s+(?:and|vs\.?|versus)\s+(?:(?:those|employees|people|the ones)\s+)?"
                  r"(?:(?:who|that)\s+)?(?:do not|don't|does not|doesn't|have not|haven't|not)(?:\s+work)?(?!\w)")
        if re.search(phrase, text, re.I):
            return [c], re.sub(phrase, " ", text, flags=re.I)
    return [], text


def requests_filter(message: str, df) -> bool:
    """True when the question restricts the rows. Grouped tables cannot filter, so they must not answer it."""
    _, text = _comparison_group(message or "", df)
    if _FILTER.search(text):
        return True
    for c in df.columns:
        if not _is_categorical(df[c]):
            continue
        col = _pattern(c)
        values = [v for v in df[c].dropna().unique() if isinstance(v, str) and v.strip()]
        if any(v.strip().casefold() not in {"yes", "no"} and _mentions(text, v.strip()) for v in values):
            return True
        if values and {v.strip().casefold() for v in values} <= {"yes", "no"}:
            alternatives = "|".join(re.escape(v.strip()) for v in values)
            if re.search(r"(?<!\w)" + col + r"\s*(?:=+|is|equals)\s*(?:" + alternatives + r")\b|"
                         r"\b(?:with|without)\s+(?:no\s+)?" + col + r"(?!\w)|"
                         r"(?<!\w)" + col + r"\s+(?:employees|staff|workers|people)\b", text, re.I):
                return True
    return False


def _group_list(text: str, columns: list) -> set:
    """Columns listed right after 'by/within/across/per/...', or written as '<column>-wise'."""
    found = {c for c in columns if re.search(_pattern(c) + r"[\s-]wise(?!\w)", text, re.I)}
    for marker in _GROUP_MARKER.finditer(text):
        rest = text[marker.end():]
        while True:
            rest = re.sub(r"^(\s|,|&|[`'\"*]|\b(and|the|or|different|various|distinct|all|each|every)\b)+", "", rest, flags=re.I)
            column = next((c for c in sorted(columns, key=lambda c: -len(str(c)))
                           if re.match(_pattern(c) + r"(?!\w)", rest, re.I)), None)
            if column is None:
                break
            found.add(column)
            rest = rest[re.match(_pattern(column), rest, re.I).end():]
    return found


def _marked_outcomes(text: str, df, columns: list) -> list:
    """Categorical columns written as an outcome: '<column> Yes/No', '<column> rate', 'rate of <column>'."""
    marked = []
    for c in columns:
        values = [re.escape(str(v).strip()) for v in df[c].dropna().unique() if str(v).strip()]
        after = "|".join(values + ["rates?"])
        if re.search(_pattern(c) + r"[`'\"*]*\s+(" + after + r")(?!\w)", text, re.I) or \
                re.search(r"\brates? of\s+" + _pattern(c) + r"(?!\w)", text, re.I):
            marked.append(c)
    return marked


def plan_grouped_analysis(message: str, df: pd.DataFrame) -> dict | None:
    text = message or ""
    compared, remainder = _comparison_group(text, df)
    if _UNSUPPORTED.search(text) or requests_filter(text, df) or not (_ANALYSIS.search(text) or _STATS.search(text)):
        return None
    if _AGGREGATE.search(text) and not _STATS.search(text):
        return None
    named = [c for c in df.columns if c in compared or _mentions(remainder, str(c))]
    numeric = [c for c in named if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    listed = _group_list(remainder, named) | set(compared)
    # A numeric column is summarised when statistics are asked for and it is not itself listed as a grouping.
    measures = [c for c in numeric if _STATS.search(text) and c not in listed]
    categorical = [c for c in named if c not in measures and _is_categorical(df[c])]

    candidates = [c for c in categorical if c not in listed]
    if len(candidates) != 1:
        marked = [c for c in _marked_outcomes(remainder, df, categorical) if c not in listed]
        candidates = marked if len(marked) == 1 else []
    if not candidates:
        return None
    outcome = candidates[0]
    groups = [c for c in categorical if c != outcome]
    if not groups and not measures:
        return None

    return {"outcome": outcome, "groups": groups, "measures": measures,
            "schema": bool(_SCHEMA.search(text)), "normalize": bool(_NORMALIZE.search(text))}


def _cell(value) -> str:
    text = str(value).replace("|", "\\|").replace("\n", " ")
    return f"'{text}'" if text != text.strip() else text


def _num(value) -> str:
    return "n/a" if pd.isna(value) else f"{float(value):,.4f}".rstrip("0").rstrip(".")


def _table(header: list, rows: list) -> list:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + ["| " + " | ".join(r) + " |" for r in rows]


def render_grouped_analysis(plan: dict, df: pd.DataFrame) -> str:
    outcome, out = plan["outcome"], []
    target = df[outcome]
    if plan["schema"]:
        rows = []
        for c in df.columns:
            s = df[c]
            values = ", ".join(_cell(v) for v in s.dropna().unique()) if s.nunique() <= 10 else f"{s.nunique()} distinct values"
            rows.append([_cell(c), str(s.dtype), str(int(s.isna().sum())), values])
        out += ["### Schema", ""] + _table(["Column", "Type", "Missing", "Values"], rows) + [""]

    labels = sorted(target.dropna().unique(), key=str)
    for column in plan["groups"]:
        keys = df[column]
        if plan["normalize"]:
            keys = keys.map(lambda v: v.strip().casefold() if isinstance(v, str) else v)
        if keys.nunique() > MAX_CATEGORIES:
            out += [f"### {_cell(outcome)} by {_cell(column)}", "",
                    f"Not computed: {_cell(column)} has more than {MAX_CATEGORIES} distinct values.", ""]
            continue
        used = keys.notna() & target.notna()
        rows = []
        for key in keys[used].value_counts().index:
            part = target[used & (keys == key)]
            n = len(part)
            row = [_cell(key), str(n)]
            for label in labels:
                count = int((part == label).sum())
                row.append(f"{count} ({count * 100 / n:.2f}%)")
            rows.append(row)
        out += [f"### {_cell(outcome)} by {_cell(column)}", ""]
        out += _table([_cell(column), "Rows"] + [f"{_cell(outcome)} = {_cell(v)}" for v in labels], rows)
        out += ["", f"Method: row counts per group; percentages are within each group. {int(used.sum())} of {len(df)} rows "
                    f"used; {int((~used).sum())} excluded (missing {_cell(column)}: {int(keys.isna().sum())}, "
                    f"missing {_cell(outcome)}: {int(target.isna().sum())})."]
        raw = df[column].dropna().astype(str)
        if not plan["normalize"] and raw.str.strip().str.casefold().nunique() < raw.nunique():
            out.append("Some labels differ only by letter case or spaces; they are kept separate, as stored.")
        if plan["normalize"]:
            out.append("Labels were trimmed and lower-cased for this answer only, as requested.")
        out.append("")

    for column in plan["measures"]:
        values = df[column]
        rows = []
        for label in labels:
            part = values[target == label]
            rows.append([_cell(label), str(len(part)), str(int(part.count())), str(int(part.isna().sum())),
                         _num(part.mean()), _num(part.median()), _num(part.std()), _num(part.min()), _num(part.max())])
        out += [f"### {_cell(column)} by {_cell(outcome)}", ""]
        out += _table([_cell(outcome), "Rows", "Valid", "Missing", "Mean", "Median", "Std", "Min", "Max"], rows)
        out += ["", f"Method: statistics over non-missing values in each group (sample std). "
                    f"{int(target.isna().sum())} rows excluded for missing {_cell(outcome)}. No correlation coefficient "
                    f"was computed, so no category was encoded as a number.", ""]

    ids = identifier_columns(df)[:1]
    note = f"Data notes: {int(df.duplicated().sum())} duplicate row(s)"
    if ids:
        repeated = df[ids[0]].dropna()
        note += f", {int(repeated.duplicated().sum())} repeated {_cell(ids[0])} value(s)"
    out.append(note + ". All are included; the dataset was not modified. These are descriptive figures, not causes.")
    return "\n".join(out)
