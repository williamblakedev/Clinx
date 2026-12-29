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
import type { DemoData } from "./store";

export const REPO = "https://github.com/williamblakedev/Clinx";
const NAV = [["", "Find the mistake"], ["reports", "Review a report"], ["results", "Results"], ["how", "How it works"]];
const TITLES: Record<string, string> = { reports: "Review a report", results: "Results", how: "How it works" };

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
    document.title = TITLES[page] ? `${TITLES[page]} · Clinx` : "Clinx: lab results you can check";
  }, [page]);
  let body: ReactNode = <Spot data={data} />;
  if (page === "reports") body = data.documents[id] ? <Report key={id} data={data} id={id} /> : <Reports data={data} />;
  if (page === "results") body = <Results />;
  if (page === "how") body = <How />;
  return (
    <>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 sm:px-6">
          <a href="#/" className="flex items-center gap-2">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-brand-600 text-sm font-bold text-white">Cx</span>
            <span className="text-lg font-semibold tracking-tight">Clinx</span>
          </a>
          <nav className="-mx-1 flex flex-wrap gap-x-2 gap-y-1 text-sm text-slate-600 sm:gap-x-4">
            {NAV.map(([to, label]) => (
              <a key={to} href={`#/${to}`} aria-current={page === to ? "page" : undefined}
                className="px-1 py-1 hover:text-slate-900 aria-[current=page]:font-semibold aria-[current=page]:text-slate-900">
                {label}
              </a>
            ))}
          </nav>
          <a href={REPO} className="ml-auto hidden text-sm text-slate-600 hover:text-slate-900 sm:block">Source on GitHub</a>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6">{body}</main>
      <footer className="mx-auto max-w-7xl border-t border-slate-200 px-4 py-6 text-xs text-slate-500 sm:px-6">
        <p>
          Every patient and report here is fictional. Clinx is a demonstration, not a medical device: don&rsquo;t use it for care. Built by{" "}
          <a className="underline hover:text-slate-800" href="https://williamblake.dev">William Blake</a>, a software engineer in Auckland, New Zealand.{" "}
          <a className="underline hover:text-slate-800" href={REPO}>Source code</a> under the AGPL-3.0.
        </p>
        <p className="mt-2">{data.code_set.notice}</p>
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
  (e: Error) => root.render(<p className="p-8 text-sm text-rose-700">{e.message}. Reload the page to try again.</p>),
);
