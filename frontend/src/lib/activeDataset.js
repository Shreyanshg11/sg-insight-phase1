// Remembers which dataset session is open, so a page refresh reopens it (with its pinned charts and history)
// instead of dropping the user on the upload page, where re-uploading the file would create a duplicate session.
const KEY = "sg-insight.activeDatasetId";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function rememberActiveDataset(datasetId, storage = globalThis.localStorage) {
  try { if (UUID.test(String(datasetId))) storage.setItem(KEY, String(datasetId)); } catch { /* storage unavailable */ }
}

export function recallActiveDataset(storage = globalThis.localStorage) {
  try {
    const value = storage.getItem(KEY);
    return value && UUID.test(value) ? value : null;
  } catch { return null; }
}

export function forgetActiveDataset(storage = globalThis.localStorage) {
  try { storage.removeItem(KEY); } catch { /* storage unavailable */ }
}

/** Existing sessions with the same filename as a file about to be uploaded (newest first, as the API returns them). */
export function sameNameSessions(sessions, filename) {
  const wanted = String(filename || "").trim().toLowerCase();
  return (sessions || []).filter((s) => String(s.filename || "").trim().toLowerCase() === wanted);
}

export function describeSession(s) {
  const when = s.last_used_at ? new Date(s.last_used_at).toLocaleString() : "unknown";
  const pins = s.pinned_chart_count ? ` · ${s.pinned_chart_count} pinned chart${s.pinned_chart_count === 1 ? "" : "s"}` : "";
  return `${s.filename} — v${s.version_count}${pins} · last used ${when}`;
}
