import { useState } from "react";
import { mlPredict } from "../../api/client";

/** Predict one new row with the model just trained (leave a field empty to treat it as missing). */
export default function PredictPanel({ datasetId, schema, target }) {
  const [values, setValues] = useState({});
  const [out, setOut] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null); setOut(null);
    const row = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "" && v != null));
    try { setOut((await mlPredict({ dataset_id: datasetId, rows: [row] })).predictions[0]); }
    catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <form onSubmit={submit} aria-labelledby="pred-h" className="space-y-3 border border-graphite-border p-4">
      <h3 id="pred-h" className="font-mono text-xs uppercase tracking-wider text-ink-500">Predict {target} for a new row</h3>
      <div className="flex flex-wrap gap-4">
        {schema.map((f) => (
          <label key={f.name} className="flex flex-col font-mono text-xs">{f.name}
            {f.type === "categorical" ? (
              <select value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} className="mt-1 bg-graphite-900 border border-graphite-border p-2">
                <option value="">(missing)</option>
                {f.options.map((o) => <option key={o}>{o}</option>)}
              </select>
            ) : (
              <input type="number" step="any" placeholder={f.min != null ? `${f.min.toFixed(2)} to ${f.max.toFixed(2)}` : ""}
                value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                className="mt-1 bg-graphite-900 border border-graphite-border p-2" />
            )}
          </label>
        ))}
      </div>
      <button type="submit" disabled={busy} className="border border-signal-amber px-4 py-2 font-mono text-xs disabled:opacity-40 focus:outline focus:outline-2">{busy ? "Predicting…" : "Predict"}</button>
      {error && <div role="alert" className="font-mono text-xs text-signal-red">{error}</div>}
      {out && (
        <p aria-live="polite" className="font-mono text-sm">Predicted {target}: <b>{String(out.predicted)}</b>
          {out.probability != null && <> (confidence {(out.probability * 100).toFixed(1)}%)</>}</p>
      )}
    </form>
  );
}
