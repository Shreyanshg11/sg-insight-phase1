import pandas as pd
import pytest
from app.engines.visualization_engine import build_chart, recommend_charts


class TestBuildChart:
    def test_histogram_bins_sum_to_row_count(self, clean_numeric_df):
        chart = build_chart(clean_numeric_df, "histogram", ["x"])
        assert sum(b["count"] for b in chart["data"]["bins"]) == len(clean_numeric_df)

    def test_bar_chart_categories_sum_to_row_count(self, categorical_df):
        chart = build_chart(categorical_df, "bar_chart", ["group"])
        assert sum(c["count"] for c in chart["data"]["categories"]) == len(categorical_df)

    def test_scatter_plot_flags_outliers(self, messy_df):
        chart = build_chart(messy_df, "scatter_plot", ["revenue", "cost"])
        outlier_count = sum(1 for p in chart["data"]["points"] if p["is_outlier"])
        assert outlier_count >= 1  # messy_df has 2 known revenue outliers

    def test_box_plot_groups_have_five_number_summary(self, categorical_df):
        chart = build_chart(categorical_df, "box_plot", ["group", "value"])
        for g in chart["data"]["groups"]:
            assert g["min"] <= g["q1"] <= g["median"] <= g["q3"] <= g["max"]

    def test_heatmap_diagonal_is_self_correlation(self, clean_numeric_df):
        chart = build_chart(clean_numeric_df, "heatmap", ["x", "y", "z"])
        idx = chart["data"]["columns"].index("x")
        assert chart["data"]["matrix"][idx][idx] == 1.0

    def test_unknown_chart_type_raises(self, clean_numeric_df):
        with pytest.raises(ValueError, match="Unknown chart_type"):
            build_chart(clean_numeric_df, "not_a_real_chart", ["x"])


class TestRecommendCharts:
    def test_returns_only_buildable_recommendations(self, messy_df):
        recs = recommend_charts(messy_df)
        assert len(recs) > 0
        for r in recs:
            # every recommendation must itself be buildable (not just proposed)
            build_chart(messy_df, r["chart_type"], r["columns"])

    def test_goal_keywords_mark_relevant_recommendations(self, messy_df):
        recs = recommend_charts(messy_df, goal_keywords=["revenue"])
        assert any(r.get("goal_relevant") for r in recs if "revenue" in r["columns"])


def test_pie_chart_uses_real_counts_and_rejects_high_cardinality():
    import pandas as pd
    from app.engines.visualization_engine import build_chart
    df = pd.DataFrame({"r": ["N"] * 6 + ["S"] * 3 + ["E"], "id": [str(i) for i in range(10)]})
    out = build_chart(df, "pie_chart", ["r"])
    sl = {s["label"]: s for s in out["data"]["slices"]}
    assert sl["N"]["count"] == 6 and sl["N"]["pct"] == 60.0
    assert abs(sum(s["pct"] for s in out["data"]["slices"]) - 100) < 0.1
    import pytest
    big = pd.DataFrame({"c": [f"v{i}" for i in range(20)]})
    with pytest.raises(ValueError):
        build_chart(big, "pie_chart", ["c"])


def test_pie_chart_pins_to_the_dashboard_and_enforces_the_category_limit_over_the_api():
    import pandas as pd
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    df = pd.DataFrame({"r": ["N"] * 6 + ["S"] * 3 + ["E"], "many": [f"v{i}" for i in range(10)] * 1})
    big = pd.DataFrame({"many": [f"v{i}" for i in range(20)], "r": ["a"] * 20})
    up = lambda d: c.post("/api/dataset/upload", files={"file": ("p.csv", d.to_csv(index=False).encode(), "text/csv")}).json()["dataset_id"]
    did, bid = up(df), up(big)
    pin = c.post("/api/dataset/dashboard/pin", json={"dataset_id": did, "chart_type": "pie_chart", "columns": ["r"], "title": "Share"})
    assert pin.status_code == 200, pin.text
    chart = pin.json()["charts"][0]
    assert chart["chart_type"] == "pie_chart" and {s["label"]: s["count"] for s in chart["data"]["slices"]} == {"N": 6, "S": 3, "E": 1}
    over = c.post("/api/dataset/dashboard/pin", json={"dataset_id": bid, "chart_type": "pie_chart", "columns": ["many"], "title": "x"})
    assert over.status_code == 400 and "8 or fewer" in over.json()["detail"]
    ex = c.post("/api/dataset/explain-chart", json={"dataset_id": did, "chart_type": "pie_chart", "columns": ["r"]})
    assert ex.status_code == 200 and ex.json().get("explanation")


def test_chart_preview_endpoint_builds_any_chart_read_only_and_enforces_pie_limit():
    import pandas as pd
    from fastapi.testclient import TestClient
    from app.core.session_store import store
    from app.main import app
    c = TestClient(app)
    df = pd.DataFrame({"r": ["N"] * 6 + ["S"] * 3 + ["E"], "u": [f"v{i}" for i in range(10)]})
    up = c.post("/api/dataset/upload", files={"file": ("p.csv", df.to_csv(index=False).encode(), "text/csv")}).json()["dataset_id"]
    before = store.get(up).current.copy()
    ok = c.post("/api/dataset/chart-preview", json={"dataset_id": up, "chart_type": "pie_chart", "columns": ["r"]})
    assert ok.status_code == 200 and {s["label"] for s in ok.json()["data"]["slices"]} == {"N", "S", "E"}
    big = pd.DataFrame({"u": [f"v{i}" for i in range(20)]})
    bid = c.post("/api/dataset/upload", files={"file": ("b.csv", big.to_csv(index=False).encode(), "text/csv")}).json()["dataset_id"]
    assert c.post("/api/dataset/chart-preview", json={"dataset_id": bid, "chart_type": "pie_chart", "columns": ["u"]}).status_code == 400
    assert c.post("/api/dataset/chart-preview", json={"dataset_id": up, "chart_type": "pie_chart", "columns": ["nope"]}).status_code == 400
    assert c.post("/api/dataset/chart-preview", json={"dataset_id": up, "chart_type": "pie_chart", "columns": []}).status_code == 400
    assert c.post("/api/dataset/chart-preview", json={"dataset_id": "missing", "chart_type": "pie_chart", "columns": ["r"]}).status_code == 404
    import pandas.testing as pdt
    pdt.assert_frame_equal(before, store.get(up).current)
