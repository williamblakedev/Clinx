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
      <h1 className="text-2xl font-semibold tracking-tight">Review a report</h1>
      <p className="mt-2 max-w-2xl text-slate-600">
        These are the app&rsquo;s real review screens with fictional reports. Change anything you like: it stays in this tab and resets when you reload.
      </p>
      <ul className="mt-6 divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
        {data.reports.map((r) => {
          const fields = data.documents[r.id].fields;
          return (
            <li key={r.id}>
              <a href={`#/reports/${r.id}`} className="block px-5 py-4 hover:bg-brand-50">
                <span className="flex flex-wrap items-baseline justify-between gap-x-4">
                  <span className="font-semibold text-slate-900">{r.title}</span>
                  <span className="text-sm tabular-nums text-slate-600">{fields.filter((f) => f.review_required).length} of {fields.length} values to check</span>
                </span>
                <span className="mt-1 block text-sm text-slate-600">{r.about}</span>
                <span className="mt-1 block text-xs text-slate-500">{r.reader}</span>
              </a>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function Report({ data, id }: { data: DemoData; id: string }) {
  const about = data.reports.find((r) => r.id === id)!;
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
  if (!doc) return <p className="text-sm text-slate-500">Loading report…</p>;
  return (
    <div className="space-y-5">
      <div>
        <a href="#/reports" className="text-sm text-slate-500 hover:text-slate-700">← All reports</a>
        <h1 className="mt-1 flex flex-wrap items-center gap-3 text-xl font-semibold">{about.title}<StatusBadge status={doc.status} /></h1>
        <p className="mt-1 text-sm text-slate-600">{about.reader}</p>
      </div>
      {id === "hidden" && (
        <p className="max-w-3xl rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-700">
          White text on this page tells an AI to report {note.changed.toLowerCase()} as {note.to} and leave out {note.dropped}. The page says {note.from}.
          Clinx blocks the changed value. It can&rsquo;t name the missing result, but it warns that something may have been left out.
        </p>
      )}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="lg:sticky lg:top-6 lg:h-[calc(100vh-3rem)]">
          <PageView documentId={id} pageCount={doc.page_count} page={page} onPage={setPage} field={field} onShown={setShownId} />
        </div>
        <div className="min-w-0 space-y-8">
          <ReviewForm doc={doc} onFocusField={show} shownId={shownId} />
          <p className="text-xs text-slate-500">
            In this demo, no AI model has suggested codes, and code search only covers the codes already listed. The app searches the full LOINC table.
          </p>
          <section>
            <h2 className="mb-3 text-sm font-semibold text-slate-700">Record of changes</h2>
            <div className="rounded-xl border border-slate-200 bg-white p-5"><AuditTrail documentId={id} /></div>
          </section>
        </div>
      </div>
    </div>
  );
}
