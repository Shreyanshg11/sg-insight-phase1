"""Regression tests: chart suitability, identifier handling and that plotted data equals the underlying DataFrame."""
import unittest

import numpy as np
import pandas as pd

from app.core.identifiers import is_identifier_column, measure_columns, name_looks_like_identifier
from app.engines.visualization_engine import build_chart, recommend_charts


def frame(n=40):
    rng = np.random.default_rng(7)
    sales = rng.normal(10000, 3000, n).round(2)
    return pd.DataFrame({"Order_ID": range(101, 101 + n), "Sales": sales,
                         "Cost": (sales * 0.6 + rng.normal(0, 50, n)).round(2),
                         "Rating": rng.integers(1, 6, n), "Region": rng.choice(list("NSEW"), n)})


class TestIdentifiers(unittest.TestCase):
    def test_name_patterns(self):
        for name in ["Order_ID", "OrderID", "Order ID", "customerId", "id", "uuid", "invoice_number"]:
            self.assertTrue(name_looks_like_identifier(name), name)
        for name in ["Sales", "paid", "valid", "Grid", "Discount"]:
            self.assertFalse(name_looks_like_identifier(name), name)

    def test_unique_integer_column_without_id_name_is_identifier_but_continuous_is_not(self):
        df = pd.DataFrame({"seq": range(1000, 1040), "price": np.linspace(1.5, 90.7, 40)})
        self.assertTrue(is_identifier_column(df["seq"]))
        self.assertFalse(is_identifier_column(df["price"]))

    def test_measure_columns_exclude_identifiers_and_text(self):
        self.assertEqual(measure_columns(frame()), ["Sales", "Cost", "Rating"])


class TestRecommendations(unittest.TestCase):
    def setUp(self):
        self.recs = recommend_charts(frame())

    def test_identifier_never_charted(self):
        for r in self.recs:
            self.assertNotIn("Order_ID", r["columns"], r["chart_type"])

    def test_no_pie_recommendation_for_numeric_data(self):
        self.assertNotIn("pie_chart", [r["chart_type"] for r in self.recs])

    def test_strongest_scatter_pair_is_sales_cost(self):
        scatter = next(r for r in self.recs if r["chart_type"] == "scatter_plot")
        self.assertEqual(set(scatter["columns"]), {"Sales", "Cost"})

    def test_discrete_numeric_gets_category_bars(self):
        bar = [r for r in self.recs if r["chart_type"] == "bar_chart" and r["columns"] == ["Rating"]]
        self.assertEqual(len(bar), 1)


class TestSuitabilityRules(unittest.TestCase):
    def setUp(self):
        self.df = frame()

    def test_pie_rejected_for_continuous_and_identifier(self):
        for col in ("Sales", "Order_ID"):
            with self.assertRaises(ValueError):
                build_chart(self.df, "pie_chart", [col])

    def test_pie_limit_message_is_the_api_contract_and_flags_identifiers(self):
        text = pd.DataFrame({"many": [f"v{i}" for i in range(20)], "r": ["a"] * 20})
        with self.assertRaises(ValueError) as ctx:
            build_chart(text, "pie_chart", ["many"])
        self.assertIn("8 or fewer", str(ctx.exception))
        self.assertIn("identifier", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            build_chart(self.df, "pie_chart", ["Order_ID"])
        self.assertIn("8 or fewer", str(ctx2.exception))

    def test_pie_allowed_for_low_cardinality_category_and_discrete_numeric(self):
        build_chart(self.df, "pie_chart", ["Region"])
        build_chart(self.df, "pie_chart", ["Rating"])

    def test_bar_rejected_for_continuous_numeric(self):
        with self.assertRaises(ValueError):
            build_chart(self.df, "bar_chart", ["Sales"])

    def test_histogram_scatter_reject_identifier_and_text(self):
        for ct, cols in (("histogram", ["Order_ID"]), ("histogram", ["Region"]),
                         ("scatter_plot", ["Order_ID", "Sales"]), ("scatter_plot", ["Sales", "Sales"])):
            with self.assertRaises(ValueError):
                build_chart(self.df, ct, cols)

    def test_unknown_column_is_a_clean_error(self):
        with self.assertRaises(ValueError):
            build_chart(self.df, "histogram", ["Nope"])

    def test_heatmap_silently_drops_identifier_but_needs_two_measures(self):
        built = build_chart(self.df, "heatmap", ["Order_ID", "Sales", "Cost"])
        self.assertEqual(built["data"]["columns"], ["Sales", "Cost"])
        with self.assertRaises(ValueError):
            build_chart(self.df, "heatmap", ["Order_ID", "Sales"])


class TestPlottedDataMatchesSource(unittest.TestCase):
    def setUp(self):
        self.df = frame()

    def test_histogram_bins_account_for_every_non_missing_row(self):
        df = self.df.copy(); df.loc[0, "Sales"] = np.nan
        built = build_chart(df, "histogram", ["Sales"])
        self.assertEqual(sum(b["count"] for b in built["data"]["bins"]), 39)

    def test_bar_counts_equal_value_counts(self):
        built = build_chart(self.df, "bar_chart", ["Region"])
        expected = self.df["Region"].value_counts().to_dict()
        self.assertEqual({c["value"]: c["count"] for c in built["data"]["categories"]}, expected)

    def test_pie_slices_sum_to_100_and_match_counts(self):
        built = build_chart(self.df, "pie_chart", ["Region"])
        self.assertEqual(sum(s["count"] for s in built["data"]["slices"]), len(self.df))
        self.assertAlmostEqual(sum(s["pct"] for s in built["data"]["slices"]), 100, delta=0.1)

    def test_scatter_points_are_real_rows_and_correlation_is_exact(self):
        built = build_chart(self.df, "scatter_plot", ["Sales", "Cost"])
        for p in built["data"]["points"]:
            row = self.df.loc[p["row_index"]]
            self.assertAlmostEqual(p["x"], row["Sales"], places=2)
            self.assertAlmostEqual(p["y"], row["Cost"], places=2)
        self.assertAlmostEqual(built["summary_stats"]["correlation"], round(self.df["Sales"].corr(self.df["Cost"]), 3), places=3)
        self.assertFalse(built["summary_stats"]["sampled"])

    def test_scatter_reports_sampling_honestly(self):
        big = pd.DataFrame({"a": np.arange(1000) * 1.5, "b": np.arange(1000) * 2.5 + 1})
        s = build_chart(big, "scatter_plot", ["a", "b"])["summary_stats"]
        self.assertEqual((s["n"], s["points_plotted"], s["sampled"]), (1000, 300, True))

    def test_heatmap_matrix_equals_pandas_corr(self):
        built = build_chart(self.df, "heatmap", ["Sales", "Cost", "Rating"])
        expected = self.df[["Sales", "Cost", "Rating"]].corr().round(3).values
        np.testing.assert_allclose(np.array(built["data"]["matrix"], dtype=float), expected, atol=1e-3)

    def test_box_plot_group_stats(self):
        built = build_chart(self.df, "box_plot", ["Region", "Sales"])
        for g in built["data"]["groups"]:
            sub = self.df[self.df["Region"] == g["category"]]["Sales"]
            self.assertEqual(g["n"], len(sub))
            self.assertAlmostEqual(g["median"], round(sub.median(), 3), places=3)

    def test_chart_recomputes_after_data_changes(self):
        changed = self.df.copy(); changed["Sales"] = changed["Sales"] * 2
        a = build_chart(self.df, "histogram", ["Sales"])["summary_stats"]["mean"]
        b = build_chart(changed, "histogram", ["Sales"])["summary_stats"]["mean"]
        self.assertAlmostEqual(b, a * 2, delta=0.02 * a)


if __name__ == "__main__":
    unittest.main()
