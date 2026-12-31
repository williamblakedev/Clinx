import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { start } from "./api";
import { loadDemo } from "./data";
import { How } from "./How";
import "./index.css";
import { Report, Reports } from "./Reports";
import { Results } from "./Results";
import { Spot } from "./Spot";
import { LIVE_URL } from "./live";
import { Try } from "./Try";
import type { DemoData } from "./store";

export const REPO = "https://github.com/williamblakedev/Clinx";
// The upload page comes first. Without the upload service, the challenge takes its place.
const NAV = [...(LIVE_URL ? [["", "Your report"]] : []), ["reports", "Examples"], ["results", "Results"], ["how", "How it works"], [LIVE_URL ? "challenge" : "", "Challenge"]];
const TITLES: Record<string, string> = { challenge: "Find the mistake", reports: "Review a report", results: "Results", how: "How it works" };

function useRoute(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/");
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const change = () => {
      setRoute(read());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  return route;
}

function App({ data }: { data: DemoData }) {
  const [page, id] = useRoute();
  useEffect(() => {
    document.title = TITLES[page] ? `${TITLES[page]} · Clinx` : "Clinx: lab report data extraction demo | William Blake";
  }, [page]);
  const front = page === "try" || (page === "challenge" && !LIVE_URL) || (id?.startsWith("live-") && data.documents[id]);
  let body: ReactNode = LIVE_URL && page !== "challenge" ? <Try data={data} /> : <Spot data={data} />;
  if (page === "reports") body = data.documents[id] ? <Report key={id} data={data} id={id} /> : <Reports data={data} />;
  if (page === "results") body = <Results />;
  if (page === "how") body = <How />;
  return (
    <>
      <header className="mx-auto flex max-w-[85rem] flex-wrap items-baseline justify-between gap-x-8 gap-y-3 px-4 pt-6 sm:px-8">
        <p className="flex items-baseline gap-3">
          <a href="#/" className="heading text-2xl">Clinx</a>
          <a href="https://williamblake.dev" className="text-sm text-ink-2 hover:text-ink">by William Blake</a>
        </p>
        <nav className="flex w-full flex-wrap justify-between gap-x-3 whitespace-nowrap text-[clamp(0.75rem,3.45vw,0.9375rem)] sm:w-auto sm:justify-start sm:gap-x-7">
          {NAV.map(([to, label]) => (
            <a key={to} href={`#/${to}`} aria-current={(front ? "" : page) === to ? "page" : undefined}
              className="py-1.5 text-ink-2 hover:text-ink aria-[current=page]:text-ink aria-[current=page]:underline aria-[current=page]:underline-offset-[0.4em]">
              {label}
            </a>
          ))}
          <a href={REPO} className="hidden py-1.5 text-ink-2 hover:text-ink sm:block">GitHub</a>
        </nav>
      </header>
      <main className="mx-auto max-w-[85rem] px-4 pb-20 pt-5 sm:px-8 sm:pt-16">{body}</main>
      <footer className="mx-auto max-w-[85rem] px-4 pb-8 text-sm text-ink-3 sm:px-8">
        <p className="border-t border-rule pt-8">
          {LIVE_URL ? "Every patient and report in the examples is fictional." : "Every patient and report here is fictional."} Clinx is a demonstration, not a medical device, so don&rsquo;t use it for care. The{" "}
          <a className="link" href={REPO}>source code</a> is open under the AGPL-3.0.
        </p>
        <p className="mt-3 max-w-[60rem] text-xs">{data.code_set.notice}</p>
      </footer>
    </>
  );
}

const root = createRoot(document.getElementById("root")!);
const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } } });
loadDemo().then(
  (data) => {
    start(data);
    root.render(<StrictMode><QueryClientProvider client={client}><App data={data} /></QueryClientProvider></StrictMode>);
  },
  (e: Error) => root.render(<p className="p-8 text-stop">{e.message}. Reload the page to try again.</p>),
);
