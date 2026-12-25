import pandas as pd

from app.core.tool_args import normalize_arguments
from app.engines.ai_engine import _check_dataset_semantics

DF = pd.DataFrame({"Name": ["a", "b"], "Salary": [1, 2], "Age": [3, 4], "Experience": [1, 9]})


def test_column_names_resolve_and_nulls_drop():
    assert normalize_arguments({"column": " salary ", "limit": None}, DF) == {"column": "Salary"}


def test_unusable_arguments_are_rejected():
    assert normalize_arguments("not json", DF) is None
    assert normalize_arguments({"column": 5}, DF) is None


def test_ambiguous_case_is_not_guessed():
    df = pd.DataFrame({"a": [1], "A": [2], "b": [3]})
    assert normalize_arguments({"column": " a "}, df) == {"column": " a "}


PROFILE = {"dataset_overview": {"column_types": {"Salary": "int", "Age": "int", "Experience": "int"}}}
FINDINGS = {"outlier_columns": {"Experience": 1}}


def test_outlier_claim_is_not_spread_to_other_clauses():
    text = "Experience has an outlier, while Salary and Age look steady. Age has no outliers."
    assert _check_dataset_semantics([text], PROFILE, FINDINGS) == []


def test_false_outlier_claim_is_still_flagged():
    assert [u["figure"] for u in _check_dataset_semantics(["Salary has outliers."], PROFILE, FINDINGS)] == ["Salary"]
