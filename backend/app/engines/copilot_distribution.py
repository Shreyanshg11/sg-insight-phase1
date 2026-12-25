"""Decides which category distributions a question requires, so an incomplete tool choice is never final.

Deliberately conservative: anything that looks filtered, comparative or cross-tabulated returns [] and keeps the normal
Copilot path (answering it with a plain unfiltered distribution would be the wrong answer).
"""
import re

import pandas as pd

MAX_CATEGORIES = 50
_NUMERIC_MAX_CATEGORIES = 10

_DISTRIBUTION = re.compile(r"%|\b(percent\w*|proportions?|shares?|distribution|breakdown|frequenc\w*|value counts?)\b", re.I)
_COUNTING = re.compile(r"\b(count|how many|number of)\b", re.I)
_PER_VALUE = re.compile(r"\b(each|every)\s+(value|category|class|level)\b", re.I)
_OUT_OF_SCOPE = re.compile(
    r"\b(where|among|amongst|whose|when|who|only for|excluding|except|compar\w*|versus|vs|rate|factors?|correlat\w*|"
    r"average|avg|mean|median|sum|min|max|minimum|maximum|chart|plot|outliers?)\b"
    r"|(%|\b(percent\w*|proportion|share))\s+(of\s+)?(the\s+)?(missing|null|blank|empty)\b", re.I)
_CROSS = re.compile(r"\b(by|per|across|within|for each|in each)\b", re.I)


def _pattern(term) -> str:
    """Matches job_role, job role, job-role and the plural job roles."""
    words = [re.escape(w) for w in re.split(r"[\s_-]+", str(term).strip()) if w]
    return r"[\s_-]+".join(words) + r"(?:es|s)?" if words else r"(?!)"


def _mentions(text: str, term: str) -> bool:
    return re.search(r"(?<!\w)" + _pattern(term) + r"(?!\w)", text, re.I) is not None


def _is_categorical(s: pd.Series) -> bool:
    distinct = s.nunique()
    if distinct > MAX_CATEGORIES:
        return False
    numeric = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
    return not numeric or distinct <= _NUMERIC_MAX_CATEGORIES


def required_distributions(message: str, df: pd.DataFrame) -> list[str]:
    """Columns whose full count distribution the question explicitly asks for ([] when unsure)."""
    text = message or ""
    if _OUT_OF_SCOPE.search(text):
        return []
    named = [c for c in df.columns if _mentions(text, str(c))]
    if not named or any(not _is_categorical(df[c]) for c in named):
        return []
    if len(named) > 1 and _CROSS.search(text):
        return []
    # A value of some OTHER column ("... in Sales") means the user wants a filtered answer.
    own = {str(v).casefold() for c in named for v in df[c].dropna().unique()}
    for column in df.columns:
        if column in named or not _is_categorical(df[column]):
            continue
        for value in df[column].dropna().unique():
            if isinstance(value, str) and len(value) > 1 and value.casefold() not in own | {"yes", "no"} \
                    and _mentions(text, value):
                return []
    wanted = []
    for c in named:
        values_named = sum(_mentions(text, str(v)) for v in df[c].dropna().unique())
        if _DISTRIBUTION.search(text) or (_COUNTING.search(text) and (values_named >= 2 or _PER_VALUE.search(text))):
            wanted.append(c)
    return wanted
