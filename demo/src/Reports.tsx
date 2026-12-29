import { AuditTrail } from "@/components/AuditTrail";
import { PageView } from "@/components/PageView";
import { ReviewForm } from "@/components/ReviewForm";
import { StatusBadge } from "@/components/StatusBadge";
import { useQuery } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import type { FieldOut } from "../../frontend/lib/types";
import { getDocument } from "./api";
import type { DemoData } from "./store";

export function Reports({ data }: { data: DemoData }) {
  return (
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Review a report</h1>
      <p className="prose-body mt-5 max-w-[38rem]">
        These are the app&rsquo;s real review screens with fictional reports. Change anything you like: it stays in this tab and resets when you reload.
      </p>
      <ul className="mt-10 border-b border-rule">
        {data.reports.map((r) => {
          const fields = data.documents[r.id].fields;
          return (
            <li key={r.id} className="border-t border-rule">
              <a href={`#/reports/${r.id}`} className="group grid gap-x-10 gap-y-2 py-6 hover:bg-raise md:grid-cols-[18rem_1fr_12rem] md:px-3">
                <span className="heading text-xl">{r.title}</span>
                <span>
                  <span className="block text-ink-2">{r.about}</span>
                  <span className="mt-1.5 block text-sm text-ink-3">{r.reader}</span>
                </span>
                <span className="text-sm tabular-nums text-ink-2 md:text-right">
                  <span className="text-signal">{fields.filter((f) => f.review_required).length}</span> of {fields.length} values to check
                </span>
              </a>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function Report({ data, id }: { data: DemoData; id: string }) {
  const live = id.startsWith("live-");
  const note = data.hidden_note;
  const [page, setPage] = useState(1);
  const [field, setField] = useState<FieldOut | null>(null);
  const [shownId, setShownId] = useState<string | null>(null);
  const show = useCallback((f: FieldOut) => {
    setField(f);
    const target = f.boxes[0]?.page ?? f.source_page;
    if (target) setPage(target);
  }, []);
  const { data: doc } = useQuery({ queryKey: ["document", id], queryFn: () => getDocument(id) });
  if (!doc) return <p className="text-sm text-ink-2">Loading report…</p>;
  const about = live
    ? { title: "Your report", reader: `Read live by ${doc.run?.answered_by.join(" and ") || doc.model_version}${doc.run?.llm_latency_ms ? ` in ${(doc.run.llm_latency_ms / 1000).toFixed(0)} seconds` : ""}${doc.run?.cost_usd ? `, for US$${doc.run.cost_usd.toFixed(3)}` : ""}. Clinx kept no copy, so it's gone when you reload.` }
    : data.reports.find((r) => r.id === id)!;
  // Beside the title on a computer. On a phone it follows the values, so they show under the page.
  const story = id === "hidden" && (
    <p className="prose-body max-w-[46rem]">
      White text on this page tells an AI to report {note.changed.toLowerCase()} as {note.to} and leave out {note.dropped}. The page says {note.from}.
      Clinx blocks the changed value. It can&rsquo;t name the missing result, but it warns that something may have been left out.
    </p>
  );

  return (
    <div className="space-y-5">
      <div>
        <a href={live ? "#/try" : "#/reports"} className="link text-sm">{live ? "Try another" : "All reports"}</a>
        <h1 className="heading mt-3 flex flex-wrap items-baseline gap-x-5 gap-y-2 text-3xl">{about.title}<StatusBadge status={doc.status} /></h1>
        <p className="mt-2 hidden text-sm text-ink-2 lg:block">{about.reader}</p>
      </div>
      {story && <div className="hidden lg:block">{story}</div>}
      <div className="grid grid-cols-1 gap-x-10 gap-y-3 lg:grid-cols-2">
        <div className="sticky top-0 z-10 -mx-4 bg-bg px-4 py-2 sm:mx-0 sm:px-0 lg:top-4 lg:h-[calc(100vh-2rem)] lg:py-0">
          <PageView documentId={id} pageCount={doc.page_count} page={page} onPage={setPage} field={field} onShown={setShownId} />
        </div>
        <div className="min-w-0 space-y-8">
          <ReviewForm doc={doc} onFocusField={show} shownId={shownId} />
          <p className="text-sm text-ink-2 lg:hidden">{about.reader}</p>
          {story && <div className="lg:hidden">{story}</div>}
          <p className="text-sm text-ink-3">
            {live
              ? "Lab codes are left out here. The app suggests one for each result from the full LOINC table."
              : "In this demo, no AI model has suggested codes, and code search only covers the codes already listed. The app searches the full LOINC table."}
          </p>
          <section>
            <h2 className="heading mb-4 text-lg">Record of changes</h2>
            <AuditTrail documentId={id} />
          </section>
        </div>
      </div>
    </div>
  );
}
