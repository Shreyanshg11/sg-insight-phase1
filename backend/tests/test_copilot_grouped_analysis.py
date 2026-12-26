import asyncio
import os

import pandas as pd
import pytest

from app.engines import copilot_engine
from app.engines.copilot_grouped import plan_grouped_analysis


def _ask(monkeypatch, df, question, history=None):
    async def never(*args, **kwargs):
        raise AssertionError("a grouped analysis must not depend on the model")

    monkeypatch.setattr(copilot_engine, "ollama_chat", never)
    return asyncio.run(copilot_engine.send_message(df, [], None, question, history or [], "f.csv", 1))


def _frame():
    return pd.DataFrame({
        "employee_id": ["E1", "E2", "E3", "E4", "E5", "E5"],
        "department": ["Ops", "Ops", "ops ", "Lab", "Lab", "Lab"],
        "job_role": ["Lead", "Staff", "Staff", "Staff", "Lead", "Lead"],
        "overtime": ["Yes", "Yes", "No", "No", "No", "No"],
        "satisfaction_score": [1.0, 3.0, None, 5.0, 4.0, 4.0],
        "attrition": ["Yes", "No", "No", "Yes", "No", "No"],
    })


@pytest.mark.parametrize("column,row", [
    ("department", "| Lab | 3 | 2 (66.67%) | 1 (33.33%) |"),
    ("job_role", "| Staff | 3 | 2 (66.67%) | 1 (33.33%) |"),
    ("overtime", "| Yes | 2 | 1 (50.00%) | 1 (50.00%) |"),
])
def test_outcome_within_each_requested_group(monkeypatch, column, row):
    result = _ask(monkeypatch, _frame(), f"For {column}, calculate attrition Yes/No counts and percentages")
    assert f"attrition by {column}" in result["reply"] and row in result["reply"]
    assert result["grounded"]


def test_raw_labels_and_duplicates_are_reported(monkeypatch):
    reply = _ask(monkeypatch, _frame(), "Attrition rate by department")["reply"]
    assert "| Ops | 2 |" in reply and "| 'ops ' | 1 |" in reply
    assert "1 duplicate row(s), 1 repeated employee_id value(s)" in reply


def test_normalization_only_when_requested(monkeypatch):
    reply = _ask(monkeypatch, _frame(), "Attrition rate by department, normalize the labels")["reply"]
    assert "| ops | 3 |" in reply


def test_numeric_statistics_by_outcome(monkeypatch):
    reply = _ask(monkeypatch, _frame(),
                 "For satisfaction_score, compare descriptive statistics between attrition Yes and No groups")["reply"]
    assert "| No | 4 | 3 | 1 | 3.6667 | 4 |" in reply
    assert "| Yes | 2 | 2 | 0 | 3 | 3 |" in reply and "No correlation coefficient" in reply


def test_missing_group_and_outcome_rows_are_excluded(monkeypatch):
    df = _frame()
    df.loc[0, "department"] = None
    df.loc[1, "attrition"] = None
    reply = _ask(monkeypatch, df, "Attrition counts by department")["reply"]
    assert "4 of 6 rows used; 2 excluded" in reply


def test_earlier_results_and_other_datasets_are_not_reused(monkeypatch):
    history = [{"role": "assistant", "content": "attrition: Yes 999, No 999"}]
    first = _ask(monkeypatch, _frame(), "Attrition rate by overtime", history)["reply"]
    other = _frame().assign(attrition="Yes")
    second = _ask(monkeypatch, other, "Attrition rate by overtime", history)["reply"]
    assert "999" not in first and "| Yes | 2 | 2 (100.00%) |" in second


@pytest.mark.parametrize("question", [
    "Attrition rate by department where overtime is Yes",
    "Attrition rate by department in Lead roles",
    "Attrition rate by salary_band",
])
def test_filtered_or_unknown_requests_are_not_planned(question):
    assert plan_grouped_analysis(question, _frame()) is None


def test_model_table_for_the_wrong_column_is_rejected(monkeypatch):
    replies = [{"message": {"content": "", "tool_calls": [{"function": {
        "name": "get_grouped_aggregation", "arguments": {"operation": "count", "group_by": ["attrition"]}}}]}},
        {"message": {"content": "done"}}]

    async def fake(*args, **kwargs):
        return replies.pop(0)

    monkeypatch.setattr(copilot_engine, "ollama_chat", fake)
    result = asyncio.run(copilot_engine.send_message(_frame(), [], None, "Show overtime", [], "f.csv", 1))
    assert result["reply"] == copilot_engine._ABSTAIN


def test_bundled_sample_matches_an_independent_crosstab(monkeypatch):
    path = os.path.join(os.path.dirname(copilot_engine.__file__), "..", "sample_data", "employee_attrition.csv")
    df = pd.read_csv(path)
    reply = _ask(monkeypatch, df, "Compare attrition patterns across department, job_role, overtime and "
                                  "satisfaction_score with percentages")["reply"]
    for column in ("department", "job_role", "overtime"):
        table = pd.crosstab(df[column], df["attrition"])
        for label, row in table.iterrows():
            shown = f"'{label}'" if label != label.strip() else label
            total = int(row.sum())
            cells = " | ".join(f"{int(v)} ({v * 100 / total:.2f}%)" for v in row[["No", "Yes"]])
            assert f"| {shown} | {total} | {cells} |" in reply


@pytest.mark.parametrize("question,group,row", [
    ("Compare attrition across different job roles using count and percentage.", "job_role",
     "| Staff | 3 | 2 (66.67%) | 1 (33.33%) |"),
    ("Compare attrition between employees who work overtime and those who do not.", "overtime",
     "| No | 4 | 3 (75.00%) | 1 (25.00%) |"),
    ("Attrition Yes/No for job_role.", "job_role", "| Lead | 3 | 2 (66.67%) | 1 (33.33%) |"),
])
def test_reported_parser_failures(monkeypatch, question, group, row):
    assert plan_grouped_analysis(question, _frame())["outcome"] == "attrition"
    assert plan_grouped_analysis(question, _frame())["groups"] == [group]
    result = _ask(monkeypatch, _frame(), question)
    assert f"### attrition by {group}" in result["reply"] and row in result["reply"]
    assert result["grounded"]


@pytest.mark.parametrize("question", [
    "Attrition rate by department for employees who work overtime",
    "Attrition rate by job role for those with overtime",
    "Attrition rate by job role for overtime employees",
    "Attrition rate by job role where overtime = Yes",
    "Attrition rate by job role in the Lab department",
])
def test_filtered_questions_never_get_an_unfiltered_table(monkeypatch, question):
    assert plan_grouped_analysis(question, _frame()) is None
    replies = [{"message": {"content": "", "tool_calls": [{"function": {
        "name": "get_grouped_aggregation", "arguments": {"operation": "count", "group_by": [
            "department", "job_role", "overtime", "attrition"][1:]}}}]}}, {"message": {"content": "done"}}]

    async def fake(*args, **kwargs):
        return replies.pop(0) if replies else {"message": {"content": "done"}}

    monkeypatch.setattr(copilot_engine, "ollama_chat", fake)
    result = asyncio.run(copilot_engine.send_message(_frame(), [], None, question, [], "f.csv", 1))
    assert result["reply"] == copilot_engine._ABSTAIN


def test_read_only_wording_is_not_mistaken_for_a_filter(monkeypatch):
    reply = _ask(monkeypatch, _frame(), "Using only the active dataset, for department, job_role and overtime, calculate "
                                        "attrition Yes/No counts and percentages.")["reply"]
    for column in ("department", "job_role", "overtime"):
        assert f"### attrition by {column}" in reply


def test_overall_distribution_still_works(monkeypatch):
    async def fake(*args, **kwargs):
        return {"message": {"content": "done"}}

    monkeypatch.setattr(copilot_engine, "ollama_chat", fake)
    result = asyncio.run(copilot_engine.send_message(
        _frame(), [], None, "For the column attrition: count Yes and No and calculate percentages", [], "f.csv", 1))
    assert "| No | 4 | 66.67% |" in result["reply"] and "| Yes | 2 | 33.33% |" in result["reply"]
