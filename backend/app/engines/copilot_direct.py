"""Deterministic Copilot replies for plain data questions.

The model only CHOOSES the tool (get_column_aggregate / get_rows). The reply the user reads is then written by code from
the tool's full, exact result, so no language model can mis-state a minimum, drop rows, or attach a value to the wrong
record. This mirrors how grouped aggregations are rendered (see _render_grouped_report in copilot_engine).
"""


def fmt(value) -> str:
    if isinstance(value, bool) or value is None:
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return str(value)


_LABEL = {"min": "Minimum", "max": "Maximum", "mean": "Average", "median": "Median", "sum": "Total", "count": "Count"}


def valid_aggregate(result) -> bool:
    return isinstance(result, dict) and "error" not in result and "value" in result and result.get("operation") in _LABEL


def valid_rows(result) -> bool:
    return isinstance(result, dict) and "error" not in result and isinstance(result.get("rows"), list) \
        and isinstance(result.get("columns"), list)


def footer(filename, version, n_rows) -> str:
    where = filename or "the active dataset"
    return f"\n\n_Computed directly from {where}" + (f" (version {version}, {n_rows:,} rows)._" if version else f" ({n_rows:,} rows)._")


def render_aggregate_report(results: list) -> str:
    lines, notes, seen = [], [], set()
    for r in results:
        key = (r["column"], r["operation"])
        if key in seen:
            continue
        seen.add(key)
        label, column = _LABEL[r["operation"]], r["column"]
        if r["value"] is None:
            lines.append(f"- **{label} {column}:** no non-missing numeric values.")
            continue
        line = f"- **{label} {column}:** {fmt(r['value'])}"
        records = r.get("records") or []
        if r["operation"] in ("min", "max") and records:
            ids = r.get("identifier_columns") or []

            def ref(rec):
                return ", ".join(f"{c} {fmt(rec[c])}" for c in ids) if ids else f"row {rec['row_number']}"
            shown = [ref(rec) for rec in records]
            if r.get("ties", 1) == 1:
                line += f" ({shown[0]})"
            else:
                line += f" — shared by {r['ties']} records: " + "; ".join(shown)
                if r["ties"] > len(shown):
                    line += f"; and {r['ties'] - len(shown)} more"
        lines.append(line)
        excluded = r.get("rows_excluded_missing") or 0
        if excluded and column not in notes:
            notes.append(column)
            lines.append(f"  ({excluded} row(s) with a missing {column} value were ignored.)")
    return "\n".join(lines)


def render_rows_report(res: dict) -> str:
    cols = res["columns"]
    if res["truncated"]:
        head = f"Showing the first {res['rows_returned']:,} of {res['rows_matching']:,} matching rows"
    else:
        head = f"Here are all {res['rows_returned']:,} matching row(s)"
    lines = [f"{head}:", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in res["rows"]:
        lines.append("| " + " | ".join("" if row.get(c) is None else fmt(row[c]) for c in cols) + " |")
    if res["truncated"]:
        lines.append(f"\n{res['rows_matching'] - res['rows_returned']:,} more row(s) not shown; ask for a narrower selection.")
    return "\n".join(lines)
