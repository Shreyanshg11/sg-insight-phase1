import { useState, useRef, useEffect } from "react";
import {
  uploadDataset,
  listSamples,
  loadSample,
  exampleReportUrl,
  getAiProviderStatus,
  listDatasetSessions,
  getDatasetInfo,
} from "../api/client";
import { sameNameSessions, describeSession } from "../lib/activeDataset";
import ErrorState from "../components/ui/ErrorState";
import { describeAiStatus, TONE_DOT_CLASS } from "../lib/aiStatus";

export default function UploadPage({ onUploaded }) {
  const [goal, setGoal] = useState("");
  const [dragging, setDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [samples, setSamples] = useState([]);
  const [sampleLoadingId, setSampleLoadingId] = useState(null);
  const [aiStatus, setAiStatus] = useState({ loading: true });
  const inputRef = useRef(null);
  const [sessions, setSessions] = useState([]);
  const [duplicate, setDuplicate] = useState(null);       // { file, datasetId }: identical content already uploaded
  const [pendingFile, setPendingFile] = useState(null);   // a file whose name matches an existing session, awaiting a choice

  useEffect(() => {
    listDatasetSessions().then((r) => setSessions(r.sessions || [])).catch(() => {});
  }, []);

  const openExisting = async (datasetId) => {
    setError(null);
    try {
      onUploaded(await getDatasetInfo(datasetId));
    } catch (e) {
      setError(e.message);
    }
  };

  useEffect(() => {
    listSamples()
      .then((r) => setSamples(r.samples))
      .catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;

    const checkAI = async () => {
      try {
        const result = await getAiProviderStatus();
        if (active) setAiStatus({ loading: false, ...result });
      } catch {
        if (active) {
          setAiStatus({
            loading: false,
            connected: false,
            model_available: false,
            status: "disconnected",
          });
        }
      }
    };

    checkAI();
    const interval = setInterval(checkAI, 30000);

    return () => {
      active = false;
      clearInterval(interval);
    };
  }, []);

  const handleFile = async (file, { allowDuplicate = false } = {}) => {
    if (!file) return;
    if (!allowDuplicate && sameNameSessions(sessions, file.name).length > 0) {
      setPendingFile(file);          // never silently create a second session with an identical filename
      return;
    }
    setPendingFile(null);
    setDuplicate(null);
    setLoading(true);
    setError(null);
    try {
      const result = await uploadDataset(file, goal.trim() || null, { allowDuplicate });
      onUploaded(result);
    } catch (e) {
      if (e.duplicateDatasetId) setDuplicate({ file, datasetId: e.duplicateDatasetId });
      else setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const handleLoadSample = async (sampleId) => {
    setSampleLoadingId(sampleId);
    setError(null);
    try {
      const result = await loadSample(sampleId);
      onUploaded(result);
    } catch (e) {
      setError(e.message);
    } finally {
      setSampleLoadingId(null);
    }
  };

  const ai = describeAiStatus(aiStatus);

  return (
    <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6 sm:py-20">
      <p className="font-mono text-xs uppercase tracking-widest text-signal-amber">
        SG-Insight
      </p>

      <h1 className="mt-2 font-display text-2xl font-semibold text-ink-100 sm:text-3xl">
        Upload a dataset to begin
      </h1>

      <p className="mt-2 max-w-lg text-sm text-ink-500">
        CSV or Excel. Every cleaning step from here is proposed with a reason
        and a confidence reading. You confirm before anything changes.
      </p>

      <div className="mt-5 flex items-center gap-2 rounded border border-graphite-border bg-graphite-900 px-3 py-2.5">
        <span
          className={`h-2 w-2 shrink-0 rounded-full ${TONE_DOT_CLASS[ai.tone]}`}
        />
        <div className="min-w-0">
          <p className="font-mono text-xs text-ink-200">
            {ai.headline}
          </p>
          <p className="mt-0.5 text-[10px] text-ink-500">
            {ai.detail}
          </p>
        </div>
      </div>
      {aiStatus.provider === "cloudflare" && (
        <p className="mt-2 rounded border border-signal-amber/30 bg-signal-amber/5 px-3 py-2 text-xs text-ink-400" role="note">
          Cloudflare AI is an external service. Copilot requests include your question and verified aggregate results;
          raw sample values and outlier rows are removed. Review AI privacy settings before using sensitive data.
        </p>
      )}

      {sessions.length > 0 && (
        <section aria-label="Your datasets" className="mt-6 rounded border border-graphite-border bg-graphite-900 p-3">
          <p className="font-mono text-xs uppercase tracking-wider text-ink-500">Your datasets ({sessions.length})</p>
          <ul className="mt-2 space-y-1">
            {sessions.map((s) => (
              <li key={s.dataset_id} className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-xs text-ink-300" title={s.dataset_id}>{describeSession(s)}</span>
                <button onClick={() => openExisting(s.dataset_id)}
                  className="shrink-0 rounded border border-graphite-border px-2 py-1 font-mono text-[11px] text-ink-300 hover:bg-graphite-700">
                  Open
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {duplicate && (
        <div role="alert" className="mt-4 rounded border border-signal-amber/40 p-3 text-xs text-ink-300">
          <p>This exact file is already in your workspace.</p>
          <div className="mt-2 flex flex-wrap gap-3">
            <button onClick={() => openExisting(duplicate.datasetId)} className="text-signal-amber">Reopen workspace</button>
            <button onClick={() => handleFile(duplicate.file, { allowDuplicate: true })}>Create separate copy</button>
            <button onClick={() => setDuplicate(null)} className="text-ink-500">Cancel</button>
          </div>
        </div>
      )}

      {pendingFile && (
        <div role="alert" className="mt-4 rounded border border-signal-amber/40 bg-signal-amber/5 p-3 text-xs text-ink-300">
          <p>You already have {sameNameSessions(sessions, pendingFile.name).length} dataset(s) named “{pendingFile.name}”. Open an existing one to keep its history and dashboard, or upload this file as a separate new session.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button onClick={() => openExisting(sameNameSessions(sessions, pendingFile.name)[0].dataset_id)}
              className="rounded border border-signal-amber/50 px-2 py-1 font-mono text-[11px] text-signal-amber">Open most recent</button>
            <button onClick={() => handleFile(pendingFile, { allowDuplicate: true })}
              className="rounded border border-graphite-border px-2 py-1 font-mono text-[11px] text-ink-300">Upload as new session</button>
            <button onClick={() => setPendingFile(null)} className="font-mono text-[11px] text-ink-500">Cancel</button>
          </div>
        </div>
      )}

      <label className="mt-8 block text-xs font-medium uppercase tracking-wider text-ink-500">
        Investigation goal{" "}
        <span className="text-ink-700">(optional, but recommended)</span>
      </label>

      <input
        value={goal}
        onChange={(e) => setGoal(e.target.value)}
        placeholder="e.g. find why revenue dropped in Q2"
        className="mt-2 w-full rounded border border-graphite-border bg-graphite-800 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-700 focus:border-signal-amber focus:outline-none"
      />

      <div
        role="button"
        tabIndex={0}
        aria-label="Upload dataset - drop a CSV or Excel file, or press Enter to browse"
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          handleFile(e.dataTransfer.files?.[0]);
        }}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        className={`mt-6 flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-10 text-center transition-colors focus-visible:outline-none sm:px-6 sm:py-14 ${
          dragging
            ? "border-signal-amber bg-graphite-800"
            : "border-graphite-border bg-graphite-900"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".csv,.xlsx,.xls"
          className="hidden"
          onChange={(e) => handleFile(e.target.files?.[0])}
        />
        <p className="font-mono text-sm text-ink-300">
          {loading
            ? "Uploading..."
            : "Drop a .csv or .xlsx file, or click to browse"}
        </p>
      </div>

      {error && (
        <div className="mt-4">
          <ErrorState message={error} onRetry={() => setError(null)} />
        </div>
      )}

      {samples.length > 0 && (
        <div className="mt-10">
          <p className="font-mono text-xs uppercase tracking-wider text-ink-500">
            Or try a sample dataset
          </p>

          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {samples.map((s) => (
              <div
                key={s.id}
                className="rounded-lg border border-graphite-border bg-graphite-900 p-3"
              >
                <p className="font-display text-sm text-ink-100">
                  {s.name}
                </p>

                <p className="mt-1 line-clamp-3 text-[11px] text-ink-500">
                  {s.description}
                </p>

                <div className="mt-2 flex flex-wrap gap-1">
                  {s.highlights.map((h) => (
                    <span
                      key={h}
                      className="rounded-full bg-graphite-700 px-2 py-0.5 font-mono text-[10px] text-ink-300"
                    >
                      {h}
                    </span>
                  ))}
                </div>

                <div className="mt-3 flex gap-2">
                  <button
                    onClick={() => handleLoadSample(s.id)}
                    disabled={sampleLoadingId === s.id}
                    className="flex-1 rounded border border-signal-amber/50 bg-signal-amber/10 px-2 py-1.5 font-mono text-[11px] text-signal-amber hover:bg-signal-amber/20 disabled:opacity-50"
                  >
                    {sampleLoadingId === s.id
                      ? "Loading..."
                      : "Load into workbench"}
                  </button>

                  <a
                    href={exampleReportUrl(s.id)}
                    target="_blank"
                    rel="noreferrer"
                    className="rounded border border-graphite-border px-2 py-1.5 font-mono text-[11px] text-ink-300 hover:bg-graphite-700"
                  >
                    View example report
                  </a>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
