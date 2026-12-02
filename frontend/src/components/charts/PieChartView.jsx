const COLORS = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `rgb(var(--c-chart-${n}))`);

/** Donut chart drawn from backend-computed slices ({label, count, pct}). */
export default function PieChartView({ slices }) {
  if (!slices?.length) return <p className="font-mono text-xs text-ink-500">No data to display.</p>;
  const total = slices.reduce((a, s) => a + s.count, 0) || 1;
  const R = 70, C = 2 * Math.PI * R;
  let offset = 0;
  return (
    <div className="flex flex-wrap items-center gap-6" role="img" aria-label="Donut chart of category share">
      <svg viewBox="0 0 200 200" width="200" height="200">
        {slices.map((s, i) => {
          const len = (s.count / total) * C;
          const el = (
            <circle key={s.label} cx="100" cy="100" r={R} fill="none" stroke={COLORS[i % COLORS.length]}
              strokeWidth="38" strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-offset}
              transform="rotate(-90 100 100)"><title>{`${s.label}: ${s.count} (${s.pct}%)`}</title></circle>
          );
          offset += len;
          return el;
        })}
      </svg>
      <ul className="space-y-1 font-mono text-xs text-ink-300">
        {slices.map((s, i) => (
          <li key={s.label}><span style={{ background: COLORS[i % COLORS.length] }} className="inline-block w-3 h-3 mr-2 align-middle" />
            {s.label}: {s.count} ({s.pct}%)</li>
        ))}
      </ul>
    </div>
  );
}
