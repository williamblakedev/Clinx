"use client";

import { fetchPageBlob } from "@/lib/api";
import type { FieldOut, SourceBox } from "@/lib/types";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { PdfViewer } from "./PdfViewer";

const STYLE: Record<SourceBox["kind"], string> = {
  value: "border-2 border-rose-600 bg-yellow-300/30",
  quote: "border border-amber-500/70 bg-amber-200/20",
};

/** The document page by page, with the place the selected value came from marked on it. */
export function PageView({
  documentId,
  pageCount,
  page,
  onPage,
  field,
  onShown,
}: {
  documentId: string;
  pageCount: number;
  page: number;
  onPage: (page: number) => void;
  field: FieldOut | null;
  /** The field whose source is on screen now, or null while its page is loading or another page is open. */
  onShown: (fieldId: string | null) => void;
}) {
  const [src, setSrc] = useState<string | null>(null);
  const [loaded, setLoaded] = useState("");
  const [wide, setWide] = useState(false);
  const [original, setOriginal] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const mark = useRef<HTMLDivElement>(null);

  const image = useQuery({
    queryKey: ["page", documentId, page],
    queryFn: () => fetchPageBlob(documentId, page),
    staleTime: Infinity,
    retry: 1,
  });

  useEffect(() => {
    if (!image.data) return;
    const url = URL.createObjectURL(image.data);
    setSrc(url);
    return () => {
      setSrc(null);
      setLoaded("");
      URL.revokeObjectURL(url);
    };
  }, [image.data]);

  const boxes = (field?.boxes ?? []).filter((b) => b.page === page);
  const first = boxes.findIndex((b) => b.kind === "value");

  const showMark = () => {
    const box = mark.current;
    const area = scroller.current;
    if (!box || !area) return;
    area.scrollTo({
      top: box.offsetTop - area.clientHeight / 2,
      left: box.offsetLeft - area.clientWidth / 3,
      behavior: "smooth",
    });
  };
  useEffect(showMark, [field?.id, page, src, wide]);

  // Its own page is showing, or it has none (then the message below says what to look for).
  const target = field ? field.boxes[0]?.page ?? field.source_page : null;
  const visible = !!field && (original || (loaded === `${documentId}/${page}` && (target == null || target === page)));
  const visibleId = visible ? field.id : null;
  useEffect(() => {
    onShown(null);
    if (!visibleId) return;
    // Long enough that pressing a key twice can't answer for a value nobody has looked at.
    const timer = setTimeout(() => onShown(visibleId), 300);
    return () => clearTimeout(timer);
  }, [visibleId, onShown]);

  const button =
    "rounded border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40";

  return (
    <div className="flex h-[70vh] flex-col gap-2 lg:h-full">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
        <button type="button" className={button} disabled={page <= 1} onClick={() => onPage(page - 1)}>
          Previous page
        </button>
        <span>
          Page {page} of {pageCount || 1}
        </span>
        <button type="button" className={button} disabled={page >= pageCount} onClick={() => onPage(page + 1)}>
          Next page
        </button>
        <button type="button" className={button} aria-pressed={wide} onClick={() => setWide(!wide)}>
          {wide ? "Fit width" : "Zoom in"}
        </button>
        <button type="button" className={button} aria-pressed={original} onClick={() => setOriginal(!original)}>
          {original ? "Show marked page" : "Open original PDF"}
        </button>
      </div>
      {original ? (
        <div className="min-h-0 flex-1">
          <PdfViewer documentId={documentId} page={page} />
        </div>
      ) : (
        <div ref={scroller} className="relative min-h-0 flex-1 overflow-auto rounded-xl border border-slate-200 bg-white">
          {image.isError ? (
            <p className="p-6 text-sm text-rose-700">Could not show this page. Try &ldquo;Open original PDF&rdquo;.</p>
          ) : !src || image.isPending ? (
            <p className="p-6 text-sm text-slate-500">Loading page…</p>
          ) : (
            <div className={`relative ${wide ? "w-[170%]" : "w-full"}`}>
              {/* A signed-in request made this picture, so next/image can't fetch it. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={src}
                alt={`Page ${page} of the document`}
                className="block w-full"
                onLoad={() => {
                  setLoaded(`${documentId}/${page}`);
                  showMark();
                }}
              />
              {boxes.map((b, i) => (
                <div
                  key={i}
                  ref={i === Math.max(first, 0) ? mark : undefined}
                  data-testid={`source-${b.kind}`}
                  className={`pointer-events-none absolute rounded-sm ${STYLE[b.kind]}`}
                  style={{
                    left: `calc(${b.x0 * 100}% - 3px)`,
                    top: `calc(${b.y0 * 100}% - 3px)`,
                    width: `calc(${(b.x1 - b.x0) * 100}% + 6px)`,
                    height: `calc(${(b.y1 - b.y0) * 100}% + 6px)`,
                  }}
                />
              ))}
            </div>
          )}
        </div>
      )}
      {field && field.boxes.length === 0 && !field.is_manual && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          The exact place isn&rsquo;t known for {field.label}.
          {field.source_text ? <> Look for &ldquo;{field.source_text}&rdquo;.</> : null}
        </p>
      )}
    </div>
  );
}
