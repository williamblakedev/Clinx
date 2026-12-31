import type { DemoData } from "./store";

/** Where Urea sits on the scan, as a share of the picture's width and height. The scan is slightly crooked, so the frame is too (index.css). */
const ROW = { left: 0.085, right: 0.81, top: 0.3312, bottom: 0.3472 };
/** The part of the page on show: its top, with the results. */
const SHOWN = 0.47;

/** What Clinx is for, before anyone uploads anything: a real misreading from the saved scan, and how it was caught. */
export function Catch({ data }: { data: DemoData }) {
  const row = data.spot.rows.find((r) => r.name === "Urea");
  if (!row) return null;
  const top = ROW.top / SHOWN;
  const bottom = ROW.bottom / SHOWN;
  return (
    <figure className="catch">
      <div className="relative overflow-hidden bg-white" style={{ aspectRatio: `1390 / ${Math.round(1970 * SHOWN)}` }}>
        <img src={`${import.meta.env.BASE_URL}data/scan-1.webp`} alt={`Scan of a fictional lab report. Its Urea row says ${row.printed}.`} className="absolute inset-x-0 top-0 w-full" />
        <span aria-hidden className="sweep" />
        <span aria-hidden className="catch-row" style={{ left: `${ROW.left * 100}%`, right: `${(1 - ROW.right) * 100}%`, top: `${top * 100}%`, height: `${(bottom - top) * 100}%` }} />
      </div>
      <figcaption className="catch-found">
        <p className="grid grid-cols-2 gap-x-6">
          <span>
            <span className="block text-sm text-ink-2">The page says</span>
            <span className="display mt-2 block text-[clamp(2.75rem,2rem+2.4vw,4.5rem)]">{row.printed}</span>
          </span>
          <span>
            <span className="block text-sm text-ink-2">The scan was read as</span>
            <span className="display mt-2 block text-[clamp(2.75rem,2rem+2.4vw,4.5rem)] text-signal">{row.read}</span>
          </span>
        </p>
        <p className="prose-body mt-5">
          Two readings of the scan disagreed, so Clinx asks a person to check. <a className="link" href="#/reports/scan">Check it yourself</a>
        </p>
      </figcaption>
    </figure>
  );
}
