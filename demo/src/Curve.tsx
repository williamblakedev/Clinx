import { useState } from "react";

type Rule = { skipped: number; rows: number; wrong: number };
const SERIES = [
  { key: "certainty only", name: "Confidence score only", short: "Score only", colour: "#257de0" },
  { key: "two reads", name: "Two readings agree", short: "Two readings", colour: "#f47230" },
  { key: "two reads + decimals", name: "Two readings and decimals", short: "And decimals", colour: "#00b894" },
];
const CUTS = [50, 60, 70, 80, 85, 90, 93, 95, 96];
const W = 760, H = 340, L = 52, R = 130, T = 16, B = 48, MAX_X = 0.45, MAX_Y = 0.07;
const x = (v: number) => L + (v / MAX_X) * (W - L - R);
const y = (v: number) => H - B - (v / MAX_Y) * (H - T - B);
const pc = (v: number, d = 0) => `${(100 * v).toFixed(d)}%`;

/** Wrong rows among those that skip review, against how many skip it. One line per rule, one dot per cut-off. */
export function Curve({ rules, reports }: { rules: Record<string, Rule>; reports: number }) {
  const [near, setNear] = useState<{ s: number; i: number } | null>(null);
  const lines = SERIES.map((s) => ({
    ...s,
    points: CUTS.map((cut) => {
      const r = rules[`${s.key}, certainty ${cut}+`];
      return { cut, ...r, cover: r.skipped / r.rows, rate: r.wrong / r.skipped };
    }),
  }));
  const shown = near && { ...lines[near.s], point: lines[near.s].points[near.i] };

  const move = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W, py = ((e.clientY - box.top) / box.height) * H;
    let best = { s: 0, i: 0, d: Infinity };
    lines.forEach((l, s) => l.points.forEach((p, i) => {
      const d = Math.hypot(x(p.cover) - px, y(p.rate) - py);
      if (d < best.d) best = { s, i, d };
    }));
    setNear(best.d < 60 ? best : null);
  };

  return (
    <figure className="mt-6 max-w-3xl rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
      <figcaption>
        <p className="font-semibold">Stricter checks let fewer wrong rows through</p>
        <p className="text-sm text-slate-600">Share of rows that skipped review and were wrong, by how many skipped. {reports} synthetic scans used for tuning.</p>
      </figcaption>
      <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm text-slate-700">
        {SERIES.map((s) => (
          <li key={s.key} className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full" style={{ background: s.colour }} />{s.name}</li>
        ))}
      </ul>
      <div className="relative mt-2 overflow-x-auto">
        <div className="relative min-w-[560px]">
          <svg viewBox={`0 0 ${W} ${H}`} className="block w-full" role="img" aria-label="Line chart. The same numbers are in the table below."
            onPointerMove={move} onPointerLeave={() => setNear(null)}>
            {[0, 0.02, 0.04, 0.06].map((v) => (
              <g key={v}>
                <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={v === 0 ? "#94a3b8" : "#e2e8f0"} />
                <text x={L - 8} y={y(v) + 4} textAnchor="end" fontSize="12" fill="#64748b">{pc(v)}</text>
              </g>
            ))}
            {[0, 0.1, 0.2, 0.3, 0.4].map((v) => (
              <text key={v} x={x(v)} y={H - B + 18} textAnchor="middle" fontSize="12" fill="#64748b">{pc(v)}</text>
            ))}
            <text x={x(MAX_X / 2)} y={H - 8} textAnchor="middle" fontSize="12" fill="#475569">Rows that skipped review</text>
            {lines.map((l, s) => (
              <g key={l.key}>
                <polyline fill="none" stroke={l.colour} strokeWidth="2" strokeLinejoin="round" points={l.points.map((p) => `${x(p.cover)},${y(p.rate)}`).join(" ")} />
                {l.points.map((p, i) => (
                  <circle key={p.cut} cx={x(p.cover)} cy={y(p.rate)} r={near?.s === s && near.i === i ? 6 : 4} fill={l.colour} stroke="#fff" strokeWidth="2" />
                ))}
                <text x={x(l.points[0].cover) + 10} y={y(l.points[0].rate) + 4} fontSize="12" fill="#334155">{l.short}</text>
              </g>
            ))}
          </svg>
          {shown && (
            <div className="pointer-events-none absolute z-10 w-52 rounded-lg border border-slate-200 bg-white p-2 text-xs text-slate-700 shadow-md"
              style={{ left: `${Math.min((x(shown.point.cover) / W) * 100, 70)}%`, top: `${Math.max((y(shown.point.rate) / H) * 100 - 34, 0)}%` }}>
              <p className="font-semibold">{shown.name}</p>
              <p>Score of {shown.point.cut} or more</p>
              <p className="tabular-nums">{shown.point.skipped.toLocaleString()} rows skipped ({pc(shown.point.cover)}), {shown.point.wrong} wrong ({pc(shown.point.rate, 1)})</p>
            </div>
          )}
        </div>
      </div>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer font-medium text-brand-700">Show the numbers</summary>
        <div className="overflow-x-auto">
          <table className="mt-2 w-full min-w-[460px] text-left tabular-nums">
            <thead className="text-xs text-slate-500"><tr><th className="py-1 pr-3 font-medium">Score at least</th>{SERIES.map((s) => <th key={s.key} className="py-1 pr-3 font-medium">{s.name}</th>)}</tr></thead>
            <tbody>
              {CUTS.map((cut, i) => (
                <tr key={cut} className={`border-t border-slate-100 ${cut === 80 ? "font-semibold" : ""}`}>
                  <td className="py-1 pr-3">{cut}{cut === 80 && " (used)"}</td>
                  {lines.map((l) => <td key={l.key} className="py-1 pr-3">{l.points[i].skipped} skipped, {l.points[i].wrong} wrong</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
