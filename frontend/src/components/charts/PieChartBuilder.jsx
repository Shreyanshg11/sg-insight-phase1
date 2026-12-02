import { useEffect, useState } from "react";
import { chartPreview, getProfile } from "../../api/client";
import ChartRecommendationCard from "./ChartRecommendationCard";

const MAX_CATEGORIES = 8;   // mirrors the backend limit; the backend remains the authority

/** "Create a pie chart": pick a low-cardinality column, preview it, then explain or pin it like any recommendation. */
export default function PieChartBuilder({ datasetId }) {
  const [columns, setColumns] = useState([]);
  const [column, setColumn] = useState("");
  const [chart, setChart] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setChart(null);
    getProfile(datasetId)
      .then((p) => {
        if (cancelled) return;
        const eligible = p.columns_detail.filter((c) => c.unique_count >= 1 && c.unique_count <= MAX_CATEGORIES);
        setColumns(eligible.map((c) => c.name));
        setColumn(eligible[0]?.name ?? "");
      })
      .catch((e) => !cancelled && setError(e.message));
    return () => { cancelled = true; };
  }, [datasetId]);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await chartPreview({ dataset_id: datasetId, chart_type: "pie_chart", columns: [column] });
      setChart({ ...res, id: `pie-${column}-${Date.now()}`, title: `Share of rows by ${column}`,
                 reason: `Each slice is one value of '${column}' as a share of all non-missing rows.`, alternative_chart_types: [] });
    } catch (e) {
      setChart(null);
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Create a pie chart" className="mb-6 rounded-lg border border-graphite-border bg-graphite-800 p-4">
      <p className="font-mono text-xs uppercase tracking-wider text-ink-500">Create a pie chart</p>
      {columns.length === 0 ? (
        <p className="mt-2 text-xs text-ink-500" data-testid="pie-no-columns">
          No column has {MAX_CATEGORIES} or fewer distinct values, so a pie chart is not available for this dataset.
        </p>
      ) : (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <label className="text-xs text-ink-300" htmlFor="pie-column">Column</label>
          <select id="pie-column" value={column} onChange={(e) => { setColumn(e.target.value); setChart(null); }}
            className="rounded border border-graphite-border bg-graphite-900 px-2 py-1 font-mono text-xs text-ink-100">
            {columns.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <button onClick={create} disabled={busy || !column}
            className="rounded border border-signal-amber/50 bg-signal-amber/10 px-3 py-1 font-mono text-xs text-signal-amber hover:bg-signal-amber/20 disabled:opacity-60">
            {busy ? "Creating…" : "Create pie chart"}
          </button>
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-signal-red">{error}</p>}
      {chart && <div className="mt-3" data-testid="pie-result"><ChartRecommendationCard datasetId={datasetId} rec={chart} /></div>}
    </section>
  );
}
