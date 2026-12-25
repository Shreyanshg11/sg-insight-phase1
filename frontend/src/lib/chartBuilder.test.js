import test from "node:test";
import assert from "node:assert/strict";
import { availableChartTypes, columnsForRole, isIdentifier, CHART_TYPES, buildColumnsPayload } from "./chartBuilder.js";

const cols = [
  { name: "Order_ID", dtype: "int64", inferred_role: "id", unique_count: 40, unique_pct: 100 },
  { name: "Sales", dtype: "float64", inferred_role: "numeric", unique_count: 40, unique_pct: 100 },
  { name: "Cost", dtype: "float64", inferred_role: "numeric", unique_count: 38, unique_pct: 95 },
  { name: "Rating", dtype: "int64", inferred_role: "numeric", unique_count: 5, unique_pct: 12.5 },
  { name: "Region", dtype: "object", inferred_role: "categorical", unique_count: 4, unique_pct: 10 },
  { name: "Product", dtype: "object", inferred_role: "categorical", unique_count: 30, unique_pct: 75 },
  { name: "order_date", dtype: "object", inferred_role: "date", unique_count: 40, unique_pct: 100 },
];
const names = (l) => l.map((c) => c.name);

test("the builder exposes every supported chart type, not just a pie", () => {
  assert.deepEqual(CHART_TYPES.map((t) => t.type).sort(),
    ["bar_chart", "box_plot", "heatmap", "histogram", "line_chart", "pie_chart", "scatter_plot"]);
});
test("identifier columns are recognised by name and role", () => {
  assert.ok(isIdentifier(cols[0]));
  assert.ok(isIdentifier({ name: "CustomerId" }));
  assert.ok(!isIdentifier({ name: "Valid" }));
});
test("measures exclude identifiers and discrete codes", () => {
  assert.deepEqual(names(columnsForRole(cols, "measure")), ["Sales", "Cost", "Rating"]);
});
test("pie accepts only low-cardinality categories or discrete numbers, never Sales or Order_ID", () => {
  assert.deepEqual(names(columnsForRole(cols, "category", "pie_chart")), ["Rating", "Region"]);
});
test("bar accepts high-cardinality text but not continuous numbers or ids", () => {
  assert.deepEqual(names(columnsForRole(cols, "category", "bar_chart")), ["Rating", "Region", "Product"]);
});
test("availability reflects the data", () => {
  const all = Object.fromEntries(availableChartTypes(cols).map((t) => [t.type, t.available]));
  assert.ok(all.bar_chart && all.histogram && all.line_chart && all.scatter_plot && all.box_plot && all.heatmap && all.pie_chart);
  const none = Object.fromEntries(availableChartTypes([cols[4]]).map((t) => [t.type, t.available]));
  assert.ok(none.bar_chart && none.pie_chart && !none.histogram && !none.scatter_plot && !none.heatmap && !none.line_chart);
});
test("heatmap payload uses every measure", () => {
  assert.deepEqual(buildColumnsPayload("heatmap", [], ["Sales", "Cost"]), ["Sales", "Cost"]);
  assert.deepEqual(buildColumnsPayload("scatter_plot", ["Sales", "Cost"], []), ["Sales", "Cost"]);
});
