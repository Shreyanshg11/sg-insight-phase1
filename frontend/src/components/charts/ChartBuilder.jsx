import { useEffect, useMemo, useState } from "react";
import { chartPreview, getProfile } from "../../api/client";
import ChartRecommendationCard from "./ChartRecommendationCard";
import { availableChartTypes, buildColumnsPayload, columnsForRole } from "../../lib/chartBuilder";

const ROLE_LABEL = { category: "Category column", measure: "Numeric column", measures: "Numeric columns", date: "Date column" };

/** "Create a chart": any supported chart type, with columns offered only where they make sense (no IDs, no pie of a
 *  continuous number). The backend re-validates every request and recomputes pinned charts from the live data. */
export default function ChartBuilder({ datasetId }) {
  const [columns, setColumns] = useState([]);
  const [type, setType] = useState("");
  const [picks, setPicks] = useState([]);
  const [chart, setChart] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setChart(null);
    getProfile(datasetId)
      .then((p) => { if (!cancelled) setColumns(p.columns_detail || []); })
      .catch((e) => !cancelled && setError(e.message));
    return () => { cancelled = true; };
  }, [datasetId]);

  const types = useMemo(() => availableChartTypes(columns), [columns]);
  const current = types.find((t) => t.type === type) || null;

  useEffect(() => {
    if (!types.length) return;
    const stillOk = types.find((t) => t.type === type && t.available);
    if (!stillOk) setType((types.find((t) => t.available) || types[0]).type);
  }, [types, type]);

  useEffect(() => {
    if (!current) return;
    setChart(null);
    setError(null);
    // default picks: first eligible column per slot; a scatter's second slot defaults to a different column
    const chosen = [];
    current.slots.forEach((slot, i) => {
      const options = slot.map((c) => c.name).filter((n) => !chosen.includes(n));
      chosen.push(options[0] ?? "");
    });
    setPicks(current.roles[0] === "measures" ? [] : chosen);
  }, [type, columns]); // eslint-disable-line react-hooks/exhaustive-deps

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const allMeasures = columnsForRole(columns, "measures").map((c) => c.name);
      const cols = buildColumnsPayload(type, picks, allMeasures);
      const res = await chartPreview({ dataset_id: datasetId, chart_type: type, columns: cols });
      setChart({ ...res, id: `${type}-${cols.join("-")}-${Date.now()}`, title: `${current.label}: ${cols.join(" vs ")}`,
                 reason: current.hint, alternative_chart_types: [] });
    } catch (e) {
      setChart(null);
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const ready = current?.available && (current.roles[0] === "measures" || picks.every(Boolean)) && !busy;

  return (
    <section aria-label="Create a chart" className="mb-6 rounded-lg border border-graphite-border bg-graphite-800 p-4">
      <p className="font-mono text-xs uppercase tracking-wider text-ink-500">Create a chart</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="text-xs text-ink-300" htmlFor="chart-type">Chart type</label>
        <select id="chart-type" value={type} onChange={(e) => setType(e.target.value)}
          className="rounded border border-graphite-border bg-graphite-900 px-2 py-1 font-mono text-xs text-ink-100">
          {types.map((t) => (
            <option key={t.type} value={t.type} disabled={!t.available}>{t.label}{t.available ? "" : " (not available for this data)"}</option>
          ))}
        </select>
        {current?.available && current.roles[0] !== "measures" && current.slots.map((slot, i) => (
          <span key={i} className="flex items-center gap-1">
            <label className="text-xs text-ink-300" htmlFor={`chart-col-${i}`}>{ROLE_LABEL[current.roles[i]]}</label>
            <select id={`chart-col-${i}`} value={picks[i] ?? ""}
              onChange={(e) => { const next = [...picks]; next[i] = e.target.value; setPicks(next); setChart(null); }}
              className="rounded border border-graphite-border bg-graphite-900 px-2 py-1 font-mono text-xs text-ink-100">
              {slot.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
            </select>
          </span>
        ))}
        <button onClick={create} disabled={!ready}
          className="rounded border border-signal-amber/50 bg-signal-amber/10 px-3 py-1 font-mono text-xs text-signal-amber hover:bg-signal-amber/20 disabled:opacity-60">
          {busy ? "Creating…" : "Create chart"}
        </button>
      </div>
      {current && <p className="mt-2 text-[11px] text-ink-500">{current.hint} Identifier columns (like Order_ID) are never offered as measures.</p>}
      {error && <p role="alert" className="mt-2 text-xs text-signal-red">{error}</p>}
      {chart && <div className="mt-3" data-testid="chart-result"><ChartRecommendationCard datasetId={datasetId} rec={chart} /></div>}
    </section>
  );
}
