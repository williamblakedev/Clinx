import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { addUpload, listUploads } from "./api";
import { Catch } from "./Catch";
import type { DemoData } from "./store";
import { getStatus, Limit, readReport, type Status } from "./live";

const SAMPLES = [["panel", "Lab panel"], ["letter", "Clinic letter"], ["scan", "Poor scan"]];

/** The report being read. Kept outside the page, so visiting another one doesn't lose it. */
let job: { file: File | null; since: number | null; problem: string | null; limited: boolean } = { file: null, since: null, problem: null, limited: false };
const watchers = new Set<() => void>();
function setJob(change: Partial<typeof job>) {
  job = { ...job, ...change };
  watchers.forEach((tell) => tell());
}
const watch = (tell: () => void) => {
  watchers.add(tell);
  return () => void watchers.delete(tell);
};
async function start(file: File): Promise<string | null> {
  setJob({ since: Date.now(), problem: null, limited: false });
  try {
    const id = addUpload(file, await readReport(file));
    setJob({ since: null, file: null });
    return id;
  } catch (e) {
    setJob({ since: null, limited: e instanceof Limit, problem: e instanceof TypeError ? "The live reader isn\u2019t answering. Check your connection and try again." : (e as Error).message });
    return null;
  }
}

export function Try({ data }: { data: DemoData }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [fictional, setFictional] = useState(job.since !== null);
  const [dragging, setDragging] = useState(false);
  const [, tick] = useState(0);
  const { file, since, problem, limited } = useSyncExternalStore(watch, () => job);
  const here = useRef(true);
  const busy = since !== null;
  const done = listUploads();

  useEffect(() => {
    here.current = true;
    getStatus().then(setStatus, () => setStatus({ open: false, why: "The live reader isn\u2019t answering.", pages: 3, bytes: 5e6 }));
    return () => {
      here.current = false;
    };
  }, []);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [busy]);

  const choose = (chosen: File | null | undefined) => {
    if (!chosen) return;
    const tooBig = status !== null && chosen.size > status.bytes;
    setJob({ file: tooBig ? null : chosen, problem: tooBig ? "This file is over 5 MB. Try a smaller scan, or fewer pages." : null, limited: false });
  };
  const sample = async (name: string) => {
    const res = await fetch(`${import.meta.env.BASE_URL}samples/${name}.pdf`);
    if (!res.ok) return setJob({ problem: "The sample didn\u2019t load. Try again." });
    choose(new File([await res.blob()], `${name}.pdf`, { type: "application/pdf" }));
    setFictional(true);
  };
  const read = async () => {
    if (!file) return;
    const id = await start(file);
    if (id && here.current) window.location.hash = `#/reports/${id}`;
  };

  return (
    <div>
      <div className="grid gap-x-16 gap-y-14 lg:grid-cols-[minmax(0,1fr)_minmax(0,27rem)] xl:grid-cols-[minmax(0,1fr)_minmax(0,34rem)]">
      <div>
      <h1 className="display max-w-[14ch] text-[clamp(2.5rem,1.5rem+3.6vw,4.75rem)]">Turn a lab report into data you can check</h1>
      <p className="prose-body mt-5 max-w-[40rem]">
        Clinx turns a lab report into structured data, shows where every value came from, and marks the ones that might be wrong. Upload up to 3 pages and about 50 results, and Claude reads them live.
      </p>

      {status && !status.open ? (
        <div className="mt-12 border-t border-rule pt-6">
          <p>{status.why} The <a className="link" href="#/reports">saved reports</a> still work.</p>
        </div>
      ) : (
        <form className="mt-12 max-w-[46rem]" onSubmit={(e) => {
          e.preventDefault();
          void read();
        }}>
          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (!busy) choose(e.dataTransfer.files[0]);
            }}
            className={`flex cursor-pointer flex-wrap items-center gap-x-5 gap-y-3 border border-dashed p-6 focus-within:border-solid focus-within:border-ink hover:border-ink ${dragging ? "border-ink bg-field" : "border-rule-strong"}`}
          >
            <span className="btn-quiet">{file ? "Change" : "Choose a file"}</span>
            <span className="min-w-0 break-all text-ink-2">{file ? file.name : "or drop it here. PDF, PNG or JPEG, up to 5 MB."}</span>
            <input type="file" accept="application/pdf,image/png,image/jpeg" className="sr-only" disabled={busy}
              onChange={(e) => {
                choose(e.target.files?.[0]);
                e.target.value = "";
              }} />
          </label>
          <p className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-2">
            <span>No report handy? Use a fictional one:</span>
            {SAMPLES.map(([name, title]) => (
              <button key={name} type="button" className="link" disabled={busy} onClick={() => void sample(name)}>{title}</button>
            ))}
          </p>

          <label className="mt-8 flex gap-3">
            <input type="checkbox" className="mt-1.5 accent-ink" checked={fictional} disabled={busy} onChange={(e) => setFictional(e.target.checked)} />
            <span>This report is fictional, or has nothing in it that identifies a person.</span>
          </label>
          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-3">
            <button type="submit" className="btn" disabled={!file || !fictional || busy || !status}>{busy ? "Reading\u2026" : "Read it"}</button>
            <p role="status" className="text-sm tabular-nums text-ink-2">
              {busy ? `${Math.round((Date.now() - since!) / 1000)} s. Long reports and scans take longer.` : ""}
            </p>
          </div>
          {problem && <p role="alert" className="mt-4 text-stop">{problem}{limited && <> The <a className="link" href="#/reports">saved reports</a> still work.</>}</p>}
        </form>
      )}

      {done.length > 0 && (
        <p className="mt-10 flex flex-wrap gap-x-5 gap-y-1">
          <span className="text-ink-2">Already read:</span>
          {done.map((r) => <a key={r.id} className="link break-all" href={`#/reports/${r.id}`}>{r.name}</a>)}
        </p>
      )}

      </div>
      <Catch data={data} />
      </div>

      <section className="mt-20 grid gap-x-12 gap-y-4 border-t border-rule pt-8 lg:grid-cols-[18rem_1fr]">
        <h2 className="heading text-2xl">What happens to your file</h2>
        <div className="prose-body max-w-[42rem] space-y-4">
          <p>
            A small server opens it, reads the text and sends that text to Anthropic, which runs the AI model. The server keeps no copy, and its logs hold no file names or contents.
          </p>
          <p>
            Anthropic normally deletes API data within 30 days and doesn&rsquo;t train on it by default. It keeps some for longer, for example if it breaks their usage policy.{" "}
            <a className="link" href="https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data">Read their terms</a>
          </p>
          <p>There are daily limits, because every report costs money to read. Clinx is a demonstration, so don&rsquo;t use the results for care.</p>
        </div>
      </section>
    </div>
  );
}
