import asyncio

import pandas as pd
import pytest

from app.engines import copilot_engine
from app.engines.copilot_distribution import required_distributions


def _msg(content="", calls=None):
    message = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in calls]
    return {"message": message, "done_reason": "stop"}


INSUFFICIENT = _msg(calls=[("get_column_aggregate", {"column": "churned", "operation": "count"})])
QUESTION = "For the column churned: count Yes and No, calculate their percentages and the total non-null records."


def _ask(monkeypatch, df, question, replies):
    queue, seen = list(replies), []

    async def fake(messages, **kwargs):
        seen.append(list(messages))
        return queue.pop(0) if queue else _msg("done")

    monkeypatch.setattr(copilot_engine, "ollama_chat", fake)
    result = asyncio.run(copilot_engine.send_message(df, [], None, question, [], "f.csv", 1))
    return result, seen


def _frame(yes, no, missing=0):
    return pd.DataFrame({"churned": ["Yes"] * yes + ["No"] * no + [None] * missing,
                         "team": (["Red", "Blue"] * (yes + no + missing))[: yes + no + missing]})


def test_incomplete_tool_result_gets_one_corrective_step(monkeypatch):
    good = _msg(calls=[("get_grouped_aggregation", {"operation": "count", "group_by": ["churned"]})])
    result, seen = _ask(monkeypatch, _frame(3, 7), QUESTION, [INSUFFICIENT, _msg("It is 10."), good])
    assert "| No | 7 | 70.00% |" in result["reply"] and "| Yes | 3 | 30.00% |" in result["reply"]
    assert "get_grouped_aggregation" in seen[2][-1]["content"]
    assert result["grounded"] and result["unverified_figures"] == []


def test_backend_completes_when_model_never_corrects(monkeypatch):
    result, seen = _ask(monkeypatch, _frame(2, 6), QUESTION, [INSUFFICIENT, _msg("8"), _msg("still 8")])
    assert "| No | 6 | 75.00% |" in result["reply"] and "| Yes | 2 | 25.00% |" in result["reply"]
    assert len(seen) == 3 and result["grounded"]


def test_nulls_are_excluded_from_denominator(monkeypatch):
    result, _ = _ask(monkeypatch, _frame(1, 3, missing=4), QUESTION, [])
    assert "| No | 3 | 75.00% |" in result["reply"] and "| Yes | 1 | 25.00% |" in result["reply"]
    assert "across 4 rows used (4 of 8 rows excluded)" in result["reply"]


def test_all_null_column_invents_nothing(monkeypatch):
    df = pd.DataFrame({"churned": [None, None]})
    result, _ = _ask(monkeypatch, df, "Percentage distribution of churned", [])
    assert "Yes" not in result["reply"] and result["grounded"]


def test_unknown_column_is_not_answered_from_another(monkeypatch):
    bad = _msg(calls=[("get_grouped_aggregation", {"operation": "count", "group_by": ["salary_band"]})])
    result, _ = _ask(monkeypatch, _frame(3, 7), "Percentage distribution of salary_band", [bad, bad, bad])
    assert result["reply"] == copilot_engine._ABSTAIN


def test_datasets_do_not_leak(monkeypatch):
    first, _ = _ask(monkeypatch, _frame(3, 7), QUESTION, [])
    second, _ = _ask(monkeypatch, _frame(9, 1), QUESTION, [])
    assert "| Yes | 3 | 30.00% |" in first["reply"]
    assert "| Yes | 9 | 90.00% |" in second["reply"] and "30.00%" not in second["reply"]


@pytest.mark.parametrize("question", [
    "What percentage of churned is Yes where team is Red?",
    "Percentage of churned in Red",
    "Churn percentage of churned by team",
    "Compare churned across team",
    "What percentage of churned is missing values? percentage of missing churned",
    "Count churned",
])
def test_out_of_scope_questions_keep_the_normal_path(question):
    assert required_distributions(question, _frame(3, 7)) == []
