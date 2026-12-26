import io

import pandas as pd
import pytest

from app.engines import copilot_engine
from app.engines.ai_engine import _build_dataset_findings
from app.engines.business_insight_engine import build_business_insights
from app.engines.eda_engine import compute_distributions, profile_dataset
from app.engines.feature_engineering_engine import apply_feature_action, generate_feature_recommendations
from app.engines.ml_engine import recommend_models, train_model
from app.engines.report_engine import build_report_data, render_html, render_markdown, render_pdf
from app.core.session_store import DatasetSession


# Synthetic rows, kept inline so the source package ships no data files.
V6_CSV = """Name,Age,Salary,Department,Experience
Aman,22,35000,IT,1
Riya,24,42000,HR,2
Karan,26,,IT,3
Neha,23,38000,Finance,1
Arjun,29,65000,IT,6
Priya,,45000,HR,3
Rahul,27,52000,Finance,4
Simran,25,48000,IT,2
"""


@pytest.fixture
def v6_frame():
    return pd.read_csv(io.StringIO(V6_CSV))


def test_business_comparisons_include_small_real_groups_and_original_labels(v6_frame):
    insights = build_business_insights(v6_frame)
    comparison = next(x for x in insights["category_numeric_comparisons"]
                      if x["category_column"] == "Department" and x["metric_column"] == "Salary")
    assert {g["category"]: g["mean"] for g in comparison["groups"]} == {
        "IT": pytest.approx(49333.333333333336), "Finance": 45000.0, "HR": 43500.0,
    }
    assert comparison["groups"][0]["category"] == "IT"
    assert "hypotheses" in comparison["interpretation_limit"]


def test_label_encoded_categories_are_not_reported_as_numeric_business_metrics(v6_frame):
    encoded, _ = apply_feature_action(v6_frame, "encoding", "label_encode", ["Department"], None, {})
    insights = build_business_insights(encoded)
    department = next(x for x in insights["segment_intelligence"] if x["column"] == "Department")
    assert {x["value"] for x in department["top_segments"]} == {"IT", "HR", "Finance"}
    assert "Department_encoded" not in insights["numeric_intelligence"]


def test_schema_has_exact_columns_types_and_non_missing_counts(v6_frame):
    profile = profile_dataset(v6_frame)
    findings = _build_dataset_findings(profile)
    assert findings["categorical_column_count"] == 2  # Name and Department
    assert profile["dataset_overview"]["column_types"] == {c: str(v) for c, v in v6_frame.dtypes.items()}
    assert {c: int(v6_frame[c].notna().sum()) for c in v6_frame.columns} == {
        "Name": 8, "Age": 7, "Salary": 7, "Department": 8, "Experience": 8,
    }


def test_existing_generated_ratio_recommendations_are_suppressed(v6_frame):
    before = generate_feature_recommendations(v6_frame)
    first = next(r for r in before if r.new_column_name == "Age_per_Salary")
    v4, _ = apply_feature_action(v6_frame, "ratio", "create_ratio", first.columns, first.new_column_name, {})
    assert not any(r.new_column_name == "Age_per_Salary" for r in generate_feature_recommendations(v4))
    second = next(r for r in generate_feature_recommendations(v4) if r.new_column_name == "Age_per_Experience")
    v5, _ = apply_feature_action(v4, "ratio", "create_ratio", second.columns, second.new_column_name, {})
    names = {r.new_column_name for r in generate_feature_recommendations(v5)}
    assert "Age_per_Salary" not in names and "Age_per_Experience" not in names
    with pytest.raises(ValueError, match="already exist"):
        apply_feature_action(v5, "ratio", "create_ratio", first.columns, first.new_column_name, {})


def test_eda_histogram_preserves_small_decimal_ranges():
    df = pd.DataFrame({"Age_per_Salary": [1e-6, 2e-6, 3e-6, 4e-6, 5e-6, 6e-6, 7e-6, 8e-6]})
    result = compute_distributions(df, "Age_per_Salary")
    assert len({x["label"] for x in result["bins"]}) > 1
    assert "0.0 - 0.0" not in {x["label"] for x in result["bins"]}
    assert result["stats"]["max"] > 0


def test_scatter_points_keep_small_positive_source_values():
    df = pd.DataFrame({"ratio": [1e-6 * n for n in range(1, 21)], "score": [n + 0.5 for n in range(1, 21)]})
    _, dispatch = copilot_engine._get_tools_and_dispatch(df, [], None)
    from app.engines.visualization_engine import build_chart
    result = build_chart(df, "scatter_plot", ["ratio", "score"])
    assert min(p["x"] for p in result["data"]["points"]) > 0
    assert len({p["x"] for p in result["data"]["points"]}) == 20


@pytest.mark.asyncio
async def test_copilot_grouped_means_and_labels_are_deterministic_with_companion_tools(monkeypatch, v6_frame):
    calls = [{"name": "get_grouped_aggregation", "arguments": {
        "operation": "mean", "value_column": "Salary", "group_by": ["Department"]}},
        {"name": "get_session_summary", "arguments": {}}]
    async def fake_chat(messages, **kwargs):
        if any(m.get("role") == "tool" for m in messages):
            return {"message": {"role": "assistant", "content": "Department 1 average salary is 99999."}}
        return {"message": {"role": "assistant", "tool_calls": [
            {"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls
        ]}}
    monkeypatch.setattr(copilot_engine, "ollama_chat", fake_chat)
    result = await copilot_engine.send_message(v6_frame, [], None, "What is the highest average salary by Department?", [], version=5)
    assert "IT" in result["reply"] and "Finance" in result["reply"] and "HR" in result["reply"]
    assert "Mean of Salary by Department" in result["reply"] and "49,333.333333" in result["reply"]
    assert "Department 1" not in result["reply"] and "99999" not in result["reply"]
    assert result["grounded"] is True


@pytest.mark.asyncio
async def test_copilot_can_distinguish_highest_average_from_highest_individual(monkeypatch, v6_frame):
    operations = ["mean", "max"]
    async def fake_chat(messages, **kwargs):
        if any(m.get("role") == "tool" for m in messages):
            return {"message": {"role": "assistant", "content": "unsupported model answer"}}
        return {"message": {"role": "assistant", "tool_calls": [
            {"function": {"name": "get_grouped_aggregation", "arguments": {
                "operation": op, "value_column": "Salary", "group_by": ["Department"]}}
            } for op in operations
        ]}}
    monkeypatch.setattr(copilot_engine, "ollama_chat", fake_chat)
    result = await copilot_engine.send_message(v6_frame, [], None,
        "Compare the highest average salary and highest individual salary by Department.", [])
    assert "Mean of Salary by Department" in result["reply"]
    assert "Maximum Salary by Department" in result["reply"]
    assert "IT" in result["reply"] and "65,000" in result["reply"]
    assert result["grounded"] is True


def test_copilot_summary_lists_the_active_schema(v6_frame):
    _, dispatch = copilot_engine._get_tools_and_dispatch(v6_frame, [], None)
    summary = dispatch["get_session_summary"]({})
    assert summary["column_names"] == list(v6_frame.columns) and summary["rows"] == 8


def test_report_exports_render_pie_and_count_only_renderable_charts(v6_frame):
    session = DatasetSession(dataset_id="v6-report", filename="v6.csv", versions=[v6_frame])
    session.pinned_charts = [
        {"id": "pie", "title": "Department share", "chart_type": "pie_chart", "columns": ["Department"]},
        {"id": "broken", "title": "Missing chart", "chart_type": "bad_type", "columns": ["Department"]},
    ]
    data = build_report_data(session)
    assert len(data["visualizations"]) == 1 and len(data["visualization_errors"]) == 1
    html = render_html(data, ["executive_summary", "visualizations"])
    markdown = render_markdown(data, ["visualizations"])
    pdf = render_pdf(data, ["visualizations"])
    assert "Visualizations (1)" in html and "Category share pie chart" in html
    assert "omitted" in html and "omitted" in markdown
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000


def test_ml_warns_about_name_as_high_cardinality_target_and_small_data(v6_frame):
    classification = next(r for r in recommend_models(v6_frame) if r["task"] == "classification")
    notes = " ".join(classification["notes"])
    assert "Name" in classification["target_candidates"]
    assert "Name" in notes and "8 classes across 8" in notes
    assert "30 non-missing target rows" in notes
    with pytest.raises(ValueError, match="At least 30 rows"):
        train_model(v6_frame, "classification", "Department", ["Age"], "random_forest")


def test_v6_profile_categorical_count_is_not_omitted():
    df = pd.DataFrame({"Name": [f"Person {i}" for i in range(8)], "Department": ["IT", "HR"] * 4,
                       "Age": range(8), "Salary": range(8), "Experience": range(8)})
    assert profile_dataset(df)["dataset_overview"]["categorical_columns"] == 2
