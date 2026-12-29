import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { fileUrl } from "./data";
import type { DemoData } from "./store";

const SWEEP = 1800; // ms for the light to read down the page

/** Part of the scan, enlarged. All numbers are shares of the page. */
function Crop({ x, y, w, h, ratio, alt }: { x: number; y: number; w: number; h: number; ratio: number; alt: string }) {
  return (
    <span role="img" aria-label={alt} className="block w-full bg-[#fff]" style={{
      aspectRatio: `${w} / ${h * ratio}`,
      backgroundImage: `url(${fileUrl("scan-1.webp")})`,
      backgroundSize: `${100 / w}% auto`,
      backgroundPosition: `${(100 * x) / (1 - w)}% ${(100 * y) / (1 - h)}%`,
    }} />
  );
}

export function Spot({ data }: { data: DemoData }) {
  const { rows, skipped } = data.spot;
  const wrong = rows.find((r) => r.read !== r.printed)!;
  const box = data.documents.scan.fields.find((f) => f.id === wrong.field_id)!.boxes.find((b) => b.kind === "value")!;
  const [tried, setTried] = useState<string[]>([]);
  const [gaveUp, setGaveUp] = useState(false);
  const [ratio, setRatio] = useState(1.414);
  const answer = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const paper = useRef<HTMLDivElement>(null);
  const mark = useRef<HTMLSpanElement>(null);
  const [line, setLine] = useState<string | null>(null);
  const found = tried.includes(wrong.name);
  const over = found || gaveUp;
  const last = tried[tried.length - 1];

  const pick = (name: string) => setTried([...tried, name]);
  useEffect(() => {
    if (over) answer.current?.focus({ preventScroll: window.innerWidth >= 1024 });
  }, [over]);

  // The line runs from the misread row, at the edge of the page, to the answer beside it.
  useLayoutEffect(() => {
    if (!over) return;
    const draw = () => {
      const [s, m, p, a] = [stage.current, mark.current, paper.current, answer.current].map((e) => e?.getBoundingClientRect());
      if (!s || !m || !p || !a || a.left < p.right) return setLine(null); // stacked on a phone
      const y = m.top + m.height / 2 - s.top;
      const end = a.top + 14 - s.top;
      const turn = a.left - 28 - s.left;
      setLine(`M${p.right - s.left} ${y} H${turn} V${end} H${a.left - 8 - s.left}`);
    };
    draw();
    const watch = new ResizeObserver(draw);
    watch.observe(stage.current!);
    return () => watch.disconnect();
  }, [over, ratio]);

  return (
    <div>
      <h1 className="display max-w-[15ch] text-[clamp(2.5rem,1.5rem+4.2vw,5.25rem)]">One of these lab results is wrong.</h1>
      <p className="prose-body mt-5 max-w-[38rem]">
        Software read {rows.length} numbers off this scan and got {rows.length - 1} right. Compare the list with the page, and pick the one that
        doesn&rsquo;t match.
      </p>
      <div ref={stage} className="relative mt-10 grid gap-x-14 gap-y-6 lg:grid-cols-[3fr_2fr]">
        {/* The printed rows fill the top half of the page. On a phone it stays in view above the list. */}
        <div className={`-mx-4 self-start sm:mx-0 ${over ? "" : "sticky top-0 z-10 bg-bg pb-3 lg:top-6 lg:pb-0"}`}>
          <div ref={paper} className="relative aspect-[1.36] overflow-hidden bg-[#fff]">
            <div className="relative w-[112%] -translate-x-[5%]">
              <img src={fileUrl("scan-1.webp")} alt="A scanned, slightly tilted lab report for a fictional patient" className="block w-full"
                onLoad={(e) => setRatio(e.currentTarget.naturalHeight / e.currentTarget.naturalWidth)} />
              {over && (
                <>
                  <span className="absolute right-0 bg-signal/15" style={{ left: `calc(${box.x0 * 100}% - 5px)`, top: `calc(${box.y0 * 100}% - 4px)`, height: `calc(${(box.y1 - box.y0) * 100}% + 8px)` }} />
                  <span ref={mark} className="absolute border-2 border-signal" style={{
                    left: `calc(${box.x0 * 100}% - 5px)`, top: `calc(${box.y0 * 100}% - 4px)`,
                    width: `calc(${(box.x1 - box.x0) * 100}% + 10px)`, height: `calc(${(box.y1 - box.y0) * 100}% + 8px)`,
                  }} />
                </>
              )}
            </div>
            <span aria-hidden className="sweep" style={{ animationDuration: `${SWEEP}ms` }} />
          </div>
        </div>
        {line && (
          <svg aria-hidden className="pointer-events-none absolute inset-0 z-10 h-full w-full overflow-visible">
            <path d={line} pathLength={1} className="lead" />
          </svg>
        )}
        <div>
          {over ? (
            <div ref={answer} tabIndex={-1} className="outline-none">
              <h2 className="heading text-2xl">{found ? `Yes. ${wrong.name} is ${wrong.printed}, not ${wrong.read}.` : `It was ${wrong.name.toLowerCase()}: ${wrong.printed}, not ${wrong.read}.`}</h2>
              <div className="mt-6 grid max-w-md grid-cols-2 gap-4">
                <figure>
                  <Crop x={box.x0 - 0.012} y={box.y0 - 0.0014} w={box.x1 - box.x0 + 0.024} h={box.y1 - box.y0 + 0.0028} ratio={ratio} alt={`The printed number, enlarged: ${wrong.printed}`} />
                  <figcaption className="mt-2 text-sm text-ink-2">Printed</figcaption>
                </figure>
                <figure className="flex flex-col">
                  <span className="heading grid flex-1 place-items-center border border-signal text-[clamp(2.5rem,4vw,3.75rem)] leading-none text-signal">{wrong.read}</span>
                  <figcaption className="mt-2 text-sm text-ink-2">Software, {wrong.certainty}% sure</figcaption>
                </figure>
              </div>
              <div className="prose-body mt-6 space-y-3">
                <p>A lost decimal point leaves a clean, ordinary number, so the software had no reason to doubt it. A high score can&rsquo;t tell you which values to trust.</p>
                <p>Clinx reads each scan twice, prepared in two different ways. The two readings disagreed here, so it asked a person to check.</p>
                <p>That caution has a price. On this poor scan, only {skipped} of the {rows.length} rows got through without a check.</p>
              </div>
              <div className="mt-7 flex flex-wrap items-center gap-x-6 gap-y-3">
                <a className="btn" href="#/reports/scan">Correct it in Clinx</a>
                <a className="link text-sm" href="#/results">See how often it&rsquo;s wrong</a>
              </div>
            </div>
          ) : (
            <>
              <ul className="border-b border-rule" aria-label="Results as they were read">
                {rows.map((r, i) => {
                  const cleared = tried.includes(r.name);
                  return (
                    <li key={r.name} className="read-in border-t border-rule" style={{ "--at": `${(SWEEP * (0.4 + (0.55 * i) / rows.length)).toFixed(0)}ms` } as CSSProperties}>
                      <button type="button" disabled={cleared} onClick={() => pick(r.name)}
                        className="group flex min-h-11 w-full items-baseline gap-3 px-2 py-2.5 text-left hover:bg-field disabled:bg-transparent disabled:text-ink-3 lg:min-h-0 lg:py-[0.42rem]">
                        <span className="flex-1">{r.name}</span>
                        <span className="text-lg font-semibold tabular-nums leading-none">{r.read}</span>
                        <span className="w-24 text-right text-sm tabular-nums text-ink-3">{cleared ? "matches" : r.range}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm">
                <p role="status" className="text-ink-2">{last ? `${last} matches the page. Try another.` : "On the right: the normal range."}</p>
                <button type="button" onClick={() => setGaveUp(true)} className="link">Show me</button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
