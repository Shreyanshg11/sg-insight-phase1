import { useState } from "react";
import { submitFeedback, listFeedback, updateFeedback, feedbackScreenshotUrl } from "../api/client";
import { settle } from "../lib/settle.js";

const EMPTY = { title: "", description: "", category: "bug", severity: "medium" };
const STATUSES = ["new", "under_review", "in_progress", "resolved", "closed"];
const field = "w-full rounded border border-graphite-border bg-graphite-950 p-2 text-xs text-ink-300";

export default function FeedbackWidget() {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [file, setFile] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [reports, setReports] = useState(null); // admin inbox; stays null unless the server allows it
  const [query, setQuery] = useState({ q: "", status: "", category: "" });
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  const loadInbox = (next = query) => {
    setQuery(next);
    const params = Object.fromEntries(Object.entries(next).filter(([, v]) => v));
    listFeedback(params).then((r) => setReports(r.reports)).catch(() => setReports(null));
  };

  const send = () => {
    setBusy(true);
    setMessage("");
    settle(() => submitFeedback(form, file), {
      onSuccess: (result) => {
        setForm(EMPTY);
        setFile(null);
        setMessage(`Sent. Report ID: ${result.id}`);
      },
      onError: setMessage,
      onDone: () => setBusy(false),
      fallback: "Check the title and description.",
    });
  };

  const change = (id, body) => settle(() => updateFeedback(id, body), {
    onSuccess: () => loadInbox(),
    onError: setMessage,
    fallback: "Could not update the report.",
  });

  return (
    <div className="fixed bottom-4 left-4 z-50">
      {open && (
        <div className="mb-2 max-h-[75vh] w-80 space-y-2 overflow-y-auto rounded border border-graphite-border bg-graphite-950 p-3 shadow-xl">
          <p className="text-xs text-ink-500">Don’t include dataset values, passwords or keys, in text or screenshots.</p>
          <input className={field} placeholder="Title" maxLength={150} value={form.title} onChange={set("title")} />
          <textarea className={field} placeholder="What happened?" rows={4} maxLength={5000} value={form.description} onChange={set("description")} />
          <select className={field} value={form.category} onChange={set("category")}>
            <option value="bug">Bug</option><option value="feature">Feature request</option><option value="general">General</option>
          </select>
          <select className={field} value={form.severity} onChange={set("severity")}>
            {["low", "medium", "high", "critical"].map((s) => <option key={s}>{s}</option>)}
          </select>
          <input type="file" accept="image/png,image/jpeg" className="text-xs text-ink-500" onChange={(e) => setFile(e.target.files[0] || null)} />
          <button disabled={busy || form.title.length < 3 || form.description.length < 5} onClick={send}
            className="rounded border border-signal-amber/50 px-3 py-1 text-xs text-signal-amber disabled:opacity-40">Send</button>
          {message && <p role="status" className="break-all text-xs text-ink-300">{message}</p>}
          {reports && (
            <div className="border-t border-graphite-border pt-2">
              <p className="text-xs text-ink-300">Admin inbox ({reports.length})</p>
              <input className={field} placeholder="Search, then press Enter" onKeyDown={(e) => e.key === "Enter" && loadInbox({ ...query, q: e.target.value })} />
              <select className={field} value={query.status} onChange={(e) => loadInbox({ ...query, status: e.target.value })}>
                <option value="">All statuses</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}
              </select>
              {reports.map((r) => (
                <details key={r.id} className="mt-2 text-xs text-ink-300">
                  <summary>{r.severity} · {r.category} · {r.title}</summary>
                  <p className="whitespace-pre-wrap">{r.description}</p>
                  <p className="text-ink-500">{r.created_at} · {r.id}</p>
                  {r.has_screenshot ? <a href={feedbackScreenshotUrl(r.id)} target="_blank" rel="noreferrer">Screenshot</a> : null}
                  <select className={field} value={r.status} onChange={(e) => change(r.id, { status: e.target.value })}>
                    {STATUSES.map((s) => <option key={s}>{s}</option>)}
                  </select>
                  <pre className="whitespace-pre-wrap text-ink-500">{r.notes}</pre>
                  <input className={field} placeholder="Internal note, then press Enter"
                    onKeyDown={(e) => { if (e.key === "Enter" && e.target.value.trim()) { change(r.id, { note: e.target.value }); e.target.value = ""; } }} />
                </details>
              ))}
            </div>
          )}
        </div>
      )}
      <button onClick={() => { if (!open) loadInbox(); setOpen(!open); }} aria-expanded={open}
        className="rounded border border-graphite-border bg-graphite-950 px-3 py-1 text-xs text-ink-300">Feedback</button>
    </div>
  );
}
