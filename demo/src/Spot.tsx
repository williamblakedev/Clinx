import { useRef, useState } from "react";
import { fileUrl } from "./data";
import type { DemoData } from "./store";

const BUTTON = "inline-block rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700";

export function Spot({ data }: { data: DemoData }) {
  const { rows, skipped } = data.spot;
  const wrong = rows.find((r) => r.read !== r.printed)!;
  const [tried, setTried] = useState<string[]>([]);
  const [gaveUp, setGaveUp] = useState(false);
  const answer = useRef<HTMLDivElement>(null);
  const found = tried.includes(wrong.name);
  const over = found || gaveUp;
  const last = tried[tried.length - 1];

  const end = () => setTimeout(() => answer.current?.focus(), 0);
  const pick = (name: string) => {
    setTried([...tried, name]);
    if (name === wrong.name) end();
  };

  return (
    <div>
      <h1 className="max-w-3xl text-3xl font-semibold tracking-tight sm:text-4xl">One of these lab results is wrong. Can you find it?</h1>
      <p className="mt-3 max-w-2xl text-slate-600">
        Software read {rows.length} numbers off this scan. {rows.length - 1} are right. Compare the list with the page and pick the one that isn&rsquo;t.
      </p>
      <div className="mt-6 grid gap-6 lg:grid-cols-[3fr_2fr]">
        {/* The printed rows fill the top half of the page. */}
        <div className="aspect-[1.36] overflow-hidden rounded-xl border border-slate-300 bg-white shadow-sm lg:sticky lg:top-6 lg:self-start">
          <img src={fileUrl("scan-1.webp")} alt="A scanned, slightly tilted lab report for a fictional patient" className="w-[112%] max-w-none -translate-x-[5%]" />
        </div>
        <div>
          {over ? (
            <div ref={answer} tabIndex={-1} className="rounded-xl border border-slate-200 bg-white p-5 outline-none">
              <h2 className="text-lg font-semibold">{found ? `Yes, it’s ${wrong.name.toLowerCase()}.` : `It was ${wrong.name.toLowerCase()}.`}</h2>
              <p className="mt-3 flex flex-wrap items-baseline gap-x-6 gap-y-2">
                <span><span className="block text-xs text-slate-500">On the page</span><span className="text-3xl font-semibold tabular-nums">{wrong.printed}</span></span>
                <span><span className="block text-xs text-slate-500">As it was read</span><span className="text-3xl font-semibold tabular-nums text-rose-700">{wrong.read}</span></span>
                <span><span className="block text-xs text-slate-500">How sure the software was</span><span className="text-3xl font-semibold tabular-nums">{wrong.certainty}%</span></span>
              </p>
              <p className="mt-4 text-sm text-slate-700">
                The decimal point got lost, and the reading software was {wrong.certainty}% sure of the result. So a high score can&rsquo;t tell you which numbers to trust.
              </p>
              <p className="mt-3 text-sm text-slate-700">
                Clinx reads each scan twice, prepared in two different ways. Here the two readings disagreed, so it asked a person to check.
              </p>
              <p className="mt-3 text-sm text-slate-700">
                That caution has a price: on this poor scan it let only {skipped} of the {rows.length} rows through without a check.
              </p>
              <div className="mt-5 flex flex-wrap items-center gap-4">
                <a className={BUTTON} href="#/reports/scan">Review this scan in Clinx</a>
                <a className="text-sm font-medium text-brand-700 hover:underline" href="#/results">See how often it&rsquo;s wrong</a>
              </div>
            </div>
          ) : (
            <>
              <ul className="overflow-hidden rounded-xl border border-slate-200 bg-white" aria-label="Results as they were read">
                {rows.map((r) => {
                  const cleared = tried.includes(r.name);
                  return (
                    <li key={r.name} className="border-b border-slate-100 last:border-0">
                      <button type="button" disabled={cleared} onClick={() => pick(r.name)}
                        className="flex w-full items-baseline gap-3 px-4 py-2 text-left text-sm hover:bg-brand-50 disabled:bg-white disabled:text-slate-400">
                        <span className="flex-1">{r.name}</span>
                        <span className="font-semibold tabular-nums">{r.read}</span>
                        <span className="w-24 text-right text-xs tabular-nums text-slate-500">{cleared ? "matches" : r.range}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 text-sm">
                <p role="status" className="text-slate-600">{last ? `${last} is right. Try another.` : "The right-hand column is the normal range."}</p>
                <button type="button" onClick={() => { setGaveUp(true); end(); }} className="font-medium text-brand-700 hover:underline">Show me</button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
