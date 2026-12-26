"""Regression tests: Copilot answers numbers and rows from the DataFrame, exactly, with correct record mapping."""
import asyncio
import unittest

import numpy as np
import pandas as pd

from app.core import dataset_queries as dq
from app.engines.ai_engine import _check_grounding
from app.engines import copilot_direct
from app.engines import copilot_engine as ce

# Mirrors the reported incident: Order_ID 101-110, mean 10,000, min 1,800 (110), max 22,000 (109), 3,200 is Order 106.


def orders():
    # 10 rows; mean exactly 10,000: choose values so sum == 100,000
    sales = [5000, 7000, 12000, 9000, 15000, 3200, 8000, 16000, 22000, 1800]
    sales[3] += 100000 - sum(sales)
    return pd.DataFrame({"Order_ID": range(101, 111), "Sales": sales})


class TestAggregates(unittest.TestCase):
    def setUp(self):
        self.df = orders()

    def test_minimum_and_record(self):
        r = dq.column_aggregate(self.df, "Sales", "min")
        self.assertEqual((r["value"], r["records"][0]["Order_ID"]), (1800, 110))

    def test_maximum_and_record(self):
        r = dq.column_aggregate(self.df, "Sales", "max")
        self.assertEqual((r["value"], r["records"][0]["Order_ID"]), (22000, 109))

    def test_mean_sum_median_count(self):
        self.assertEqual(dq.column_aggregate(self.df, "Sales", "mean")["value"], 10000)
        self.assertEqual(dq.column_aggregate(self.df, "Sales", "sum")["value"], 100000)
        self.assertEqual(dq.column_aggregate(self.df, "Sales", "count")["value"], 10)
        self.assertEqual(dq.column_aggregate(self.df, "Sales", "median")["value"], float(self.df["Sales"].median()))

    def test_missing_values_excluded_and_reported(self):
        df = self.df.copy(); df.loc[0, "Sales"] = np.nan
        r = dq.column_aggregate(df, "Sales", "min")
        self.assertEqual((r["value"], r["rows_excluded_missing"], r["rows_used"]), (1800, 1, 9))

    def test_all_missing(self):
        df = pd.DataFrame({"Order_ID": [1, 2], "Sales": [np.nan, np.nan]})
        self.assertIsNone(dq.column_aggregate(df, "Sales", "max")["value"])

    def test_ties_report_every_record(self):
        df = pd.DataFrame({"Order_ID": [1, 2, 3], "Sales": [5, 5, 9]})
        r = dq.column_aggregate(df, "Sales", "min")
        self.assertEqual((r["ties"], [x["Order_ID"] for x in r["records"]]), (2, [1, 2]))

    def test_duplicate_rows_do_not_corrupt_results(self):
        df = pd.concat([orders(), orders().iloc[[9]]], ignore_index=True)     # duplicate of the min row
        r = dq.column_aggregate(df, "Sales", "min")
        self.assertEqual((r["value"], r["ties"]), (1800, 2))

    def test_non_numeric_and_unknown_columns_error(self):
        df = pd.DataFrame({"Region": ["a", "b"], "Sales": [1, 2]})
        with self.assertRaises(ValueError):
            dq.column_aggregate(df, "Region", "max")
        with self.assertRaises(ValueError):
            dq.column_aggregate(df, "Nope", "max")


class TestRowQueries(unittest.TestCase):
    def setUp(self):
        self.df = orders()

    def test_all_rows_returned_not_five(self):
        res = dq.query_rows(self.df, ["Sales"])
        self.assertEqual((res["rows_returned"], res["truncated"]), (10, False))
        self.assertEqual([r["Order_ID"] for r in res["rows"]], list(range(101, 111)))      # 101-110, never 10-19

    def test_value_maps_to_correct_order(self):
        res = dq.query_rows(self.df, ["Sales"], filters=[{"column": "Sales", "op": "eq", "value": 3200}])
        self.assertEqual([r["Order_ID"] for r in res["rows"]], [106])

    def test_filter_sort_limit(self):
        res = dq.query_rows(self.df, ["Sales"], filters=[{"column": "Sales", "op": "gt", "value": 10000}],
                            sort_by="Sales", descending=True, limit=2)
        self.assertEqual([(r["Order_ID"], r["Sales"]) for r in res["rows"]], [(109, 22000), (108, 16000)])
        self.assertEqual((res["rows_matching"], res["truncated"]), (4, True))

    def test_missing_filters(self):
        df = self.df.copy(); df.loc[2, "Sales"] = np.nan
        res = dq.query_rows(df, ["Sales"], filters=[{"column": "Sales", "op": "is_missing"}])
        self.assertEqual([r["Order_ID"] for r in res["rows"]], [103])
        self.assertIsNone(res["rows"][0]["Sales"])

    def test_cap_is_reported_honestly(self):
        big = pd.DataFrame({"Order_ID": range(1, 501), "v": range(500)})
        res = dq.query_rows(big, ["v"])
        self.assertEqual((res["rows_returned"], res["rows_matching"], res["truncated"]), (200, 500, True))

    def test_unknown_column_and_operator(self):
        with self.assertRaises(ValueError):
            dq.query_rows(self.df, ["Nope"])
        with self.assertRaises(ValueError):
            dq.query_rows(self.df, ["Sales"], filters=[{"column": "Sales", "op": "wat", "value": 1}])


class ScriptedModel:
    """Stands in for the LLM: replays scripted responses and records every request (messages + tools)."""

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    async def __call__(self, messages, *, tools=None, json_mode=False, temperature=0.2, max_tokens=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        if not self.script:
            raise AssertionError("unexpected extra model call")
        return self.script.pop(0)


def tool_call(*calls):
    return {"message": {"role": "assistant", "content": "",
                        "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]}}


def draft(text="Done gathering."):
    return {"message": {"role": "assistant", "content": text}}


class TestRenderedFromToolResults(unittest.TestCase):
    """The model only picks the tool; the reply is written by code from the exact DataFrame result."""

    def setUp(self):
        self.df = orders()
        self._orig = ce.ollama_chat

    def tearDown(self):
        ce.ollama_chat = self._orig

    def ask(self, message, model, **kw):
        ce.ollama_chat = model
        return asyncio.run(ce.send_message(df=self.df, goal_keywords=[], investigation_goal=None, message=message,
                                           history=kw.get("history", []), filename="sales.csv", version=2))

    def test_min_and_max_exact_text_even_if_the_model_text_is_wrong(self):
        model = ScriptedModel(tool_call(("get_column_aggregate", {"column": "Sales", "operation": "min"}),
                                        ("get_column_aggregate", {"column": "Sales", "operation": "max"})),
                              draft("The minimum is 5,000 (Order_ID 101) and the maximum is 15,000 (Order_ID 105)."))
        out = self.ask("What are the minimum and maximum Sales?", model)
        self.assertIn("**Minimum Sales:** 1,800 (Order_ID 110)", out["reply"])
        self.assertIn("**Maximum Sales:** 22,000 (Order_ID 109)", out["reply"])
        self.assertNotIn("5,000", out["reply"])
        self.assertIn("sales.csv", out["reply"])
        self.assertEqual((out["unverified_figures"], out["grounded"]), ([], True))
        self.assertEqual(len(model.calls), 2)                      # tool call + draft; no second generation

    def test_average_is_exact_and_not_flagged(self):
        model = ScriptedModel(tool_call(("get_column_aggregate", {"column": "sales", "operation": "mean"})), draft())
        out = self.ask("What is the average Sales?", model)
        self.assertIn("**Average Sales:** 10,000", out["reply"])
        self.assertEqual(out["unverified_figures"], [])

    def test_row_listing_is_complete_and_mapped(self):
        model = ScriptedModel(tool_call(("get_rows", {"columns": ["Sales"]})), draft())
        out = self.ask("Show all Sales values", model)
        for oid, sales in zip(self.df["Order_ID"], self.df["Sales"]):
            self.assertIn(f"| {oid} | {sales:,} |", out["reply"])
        self.assertEqual(out["unverified_figures"], [])

    def test_row_listing_beyond_model_context_is_still_complete(self):
        big = pd.DataFrame({"Order_ID": range(1, 181), "Sales": range(1000, 1180)})
        ce.ollama_chat = ScriptedModel(tool_call(("get_rows", {"columns": ["Sales"]})), draft())
        out = asyncio.run(ce.send_message(df=big, goal_keywords=[], investigation_goal=None,
                                          message="List every Sales value", history=[]))
        self.assertEqual(out["reply"].count("\n| ") - 1, 180)          # header row + 180 data rows
        self.assertIn("| 180 | 1,179 |", out["reply"])
        self.assertEqual(out["unverified_figures"], [])

    def test_tool_errors_fall_back_to_the_model_instead_of_inventing(self):
        model = ScriptedModel(tool_call(("get_column_aggregate", {"column": "Nope", "operation": "min"})), draft("Cannot.") ,
                              {"message": {"role": "assistant", "content": '{"reply": "That column does not exist.", "proposed_action": null, "has_more_suggestions": false}'}})
        out = self.ask("minimum Nope", model)
        self.assertIn("does not exist", out["reply"])

    def test_system_prompt_is_a_single_message_with_dataset_context(self):
        model = ScriptedModel(draft("hi"), {"message": {"role": "assistant", "content": '{"reply": "ok", "proposed_action": null, "has_more_suggestions": false}'}})
        self.ask("hello", model)
        roles = [m["role"] for m in model.calls[0]["messages"]]
        self.assertEqual(roles, ["system", "user"])
        system = model.calls[0]["messages"][0]["content"]
        self.assertIn("sales.csv v2", system)
        self.assertIn("Order_ID", system)

    def test_outlier_style_question_reaches_the_model_and_uses_outlier_analysis(self):
        rng = np.random.default_rng(3)
        df = pd.DataFrame({"Frequency": np.round(rng.lognormal(4.6, 0.9, 5000), 0)})
        median = float(df["Frequency"].median())
        for i, row in enumerate((10, 20, 30)):
            df.loc[row, "Frequency"] = round(median * 100 * (1 + 0.5 * i))
        model = ScriptedModel(tool_call(("get_outlier_analysis", {"column": "Frequency"})), draft())
        ce.ollama_chat = model
        out = asyncio.run(ce.send_message(
            df=df, goal_keywords=[], investigation_goal=None, history=[],
            message="How many potential data-quality issues are there in Frequency? Can you show the actual suspicious values?"))
        self.assertEqual(len(model.calls), 2)                      # model chose the tool; never short-circuited
        self.assertIn("Highest-priority flagged values", out["reply"])
        self.assertNotIn("matching row(s)", out["reply"])          # real outlier analysis, not generic row retrieval


class TestRenderers(unittest.TestCase):
    def test_ties_and_missing_notes(self):
        df = pd.DataFrame({"Order_ID": [1, 2, 3], "Sales": [5, 5, np.nan]})
        text = copilot_direct.render_aggregate_report([dq.column_aggregate(df, "Sales", "min")])
        self.assertIn("shared by 2 records: Order_ID 1; Order_ID 2", text)
        self.assertIn("1 row(s) with a missing Sales value were ignored", text)

    def test_validity_guards(self):
        self.assertFalse(copilot_direct.valid_aggregate({"error": "x"}))
        self.assertFalse(copilot_direct.valid_rows({"rows": []}))


class TestGroundingFalsePositives(unittest.TestCase):
    def test_correct_average_with_id_range_not_flagged(self):
        res = {"r": {"mean": 10000.0, "first": 101, "last": 110}}
        self.assertEqual(_check_grounding(["The average Sales is 10,000 across Order_ID 101-110."], res), [])

    def test_invented_numbers_are_still_flagged(self):
        res = {"r": {"mean": 10000.0}}
        self.assertEqual([u["figure"] for u in _check_grounding(["Average is 10,000 and max is 15,000"], res)], ["15,000"])


if __name__ == "__main__":
    unittest.main()
