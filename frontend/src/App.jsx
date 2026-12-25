import { useState, useEffect, useCallback } from "react";
import UploadPage from "./pages/UploadPage";
import WorkbenchPage from "./pages/WorkbenchPage";
import AuthGate from "./components/AuthGate";
import FeedbackWidget from "./components/FeedbackWidget";
import LoadingState from "./components/ui/LoadingState";
import { getDatasetInfo } from "./api/client";
import { rememberActiveDataset, recallActiveDataset, forgetActiveDataset } from "./lib/activeDataset";

export default function App() {
  const [dataset, setDataset] = useState(null);
  // Reopening the remembered dataset after a refresh keeps pinned charts, history and the chosen session.
  const [restoring, setRestoring] = useState(() => recallActiveDataset() !== null);

  useEffect(() => {
    const remembered = recallActiveDataset();
    if (!remembered) return undefined;
    let cancelled = false;
    getDatasetInfo(remembered)
      .then((info) => { if (!cancelled) setDataset(info); })
      .catch((e) => {
        // Only a definite "not found" forgets the session; a network/auth hiccup must not make it look lost.
        if (!cancelled && /not found/i.test(e.message || "")) forgetActiveDataset();
      })
      .finally(() => { if (!cancelled) setRestoring(false); });
    return () => { cancelled = true; };
  }, []);

  const open = useCallback((info) => {
    rememberActiveDataset(info.dataset_id);
    setDataset(info);
  }, []);

  // Leaves the workbench WITHOUT deleting anything: the session stays on disk and can be reopened from the list.
  const switchDataset = useCallback(() => {
    forgetActiveDataset();
    setDataset(null);
  }, []);

  return (
    <AuthGate><div className="min-h-screen bg-graphite-950">
      {restoring ? (
        <div className="flex h-screen items-center justify-center"><LoadingState message="Reopening your dataset…" /></div>
      ) : dataset ? (
        // key: every piece of per-dataset UI state (Copilot chat, tabs, filters) resets when a different dataset opens
        <WorkbenchPage key={dataset.dataset_id} dataset={dataset} onSwitchDataset={switchDataset} />
      ) : (
        <UploadPage onUploaded={open} />
      )}
      <FeedbackWidget />
    </div></AuthGate>
  );
}
