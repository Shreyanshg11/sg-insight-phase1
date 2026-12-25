// Custom chart builder: which chart types exist and which columns each one may use. The backend stays the authority
// (it re-validates every request); this only keeps the picker from offering nonsense (e.g. a pie of Order_ID).
const ID_SEPARATED = /(^|[^A-Za-z0-9])(id|uuid|guid|key|index|idx|no|num|number)$/i;
const ID_CAMEL = /[a-z0-9](ID|Id)$/;            // case-sensitive on purpose: OrderID / customerId, but not "Valid" or "Paid"
const ID_NAME = { test: (name) => ID_SEPARATED.test(name) || ID_CAMEL.test(name) };
const MAX_DISCRETE = 8;

export const CHART_TYPES = [
  { type: "bar_chart", label: "Bar chart", roles: ["category"], hint: "Counts per category (or per value of a discrete number)." },
  { type: "histogram", label: "Histogram", roles: ["measure"], hint: "Distribution of one numeric column." },
  { type: "line_chart", label: "Line chart", roles: ["date"], hint: "Row volume over time." },
  { type: "scatter_plot", label: "Scatter plot", roles: ["measure", "measure"], hint: "Relationship between two numeric columns." },
  { type: "box_plot", label: "Box plot", roles: ["category", "measure"], hint: "Spread of a number across groups." },
  { type: "heatmap", label: "Correlation heatmap", roles: ["measures"], hint: "Pairwise correlation of numeric columns." },
  { type: "pie_chart", label: "Pie / donut chart", roles: ["category"], hint: `Share of rows for a column with at most ${MAX_DISCRETE} values.` },
];

const isNumeric = (c) => /int|float|number|double|decimal/i.test(c.dtype || "") || c.inferred_role === "numeric";
export const isIdentifier = (c) => c.inferred_role === "id" || ID_NAME.test(c.name || "");
const isDiscrete = (c) => c.unique_count >= 2 && c.unique_count <= MAX_DISCRETE && (c.unique_pct ?? 0) <= 50;

export function columnsForRole(columns, role, chartType) {
  const cols = columns || [];
  if (role === "measure" || role === "measures") return cols.filter((c) => isNumeric(c) && !isIdentifier(c) && c.unique_count > 2);
  if (role === "date") return cols.filter((c) => c.inferred_role === "date");
  if (role === "category") {
    return cols.filter((c) => {
      if (isIdentifier(c) || c.inferred_role === "date" || c.unique_count < 1) return false;
      if (isNumeric(c)) return isDiscrete(c);                       // numeric columns only when they behave like categories
      return chartType === "pie_chart" ? c.unique_count <= MAX_DISCRETE : true;
    });
  }
  return cols;
}

export function availableChartTypes(columns) {
  return CHART_TYPES.map((t) => {
    const slots = t.roles.map((r) => columnsForRole(columns, r, t.type));
    const needed = t.roles[0] === "measures" ? 2 : t.roles.length;
    const ok = t.roles[0] === "measures" ? slots[0].length >= 2
      : slots.every((s, i) => s.length > 0) && !(t.type === "scatter_plot" && slots[0].length < 2);
    return { ...t, available: ok, slots, needed };
  });
}

export function buildColumnsPayload(type, picks, allMeasures) {
  if (type === "heatmap") return allMeasures;
  return picks.filter(Boolean);
}
