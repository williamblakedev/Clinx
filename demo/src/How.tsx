import { REPO } from "./main";

const STEPS: [string, string, string][] = [
  ["Read the page", "Code", "Text and its position come from the PDF. A scan goes through text recognition twice, prepared differently each time."],
  ["Pull out the results", "AI model", "Claude returns each value with the exact words it came from. Code works out where they are on the page, not the model."],
  ["Check the evidence", "Code", "The words must be on the page, and the value, unit and date must be in those words. Common wordings that give orders to an AI are caught here too, but unusual ones can get past."],
  ["Suggest a lab code", "Search, then AI model", "Search finds up to 20 LOINC codes. The model picks a number from that list or says it isn’t sure, so it can’t make up a code."],
  ["Ask a person", "Person", "Anything doubtful goes to a reviewer, with the place marked on the page. Approving a report takes a second person: nobody can approve their own review."],
  ["Export", "Code", "Approved data leaves as JSON, CSV or FHIR. Every change is in a log that shows if anyone has altered it."],
];
const WHO: Record<string, string> = { Code: "bg-slate-200 text-slate-800", Person: "bg-emerald-100 text-emerald-900" };

export function How() {
  return (
    <div className="max-w-3xl">
      <h1 className="text-3xl font-semibold tracking-tight">The model reads. Code checks. A person decides.</h1>
      <p className="mt-3 text-slate-600">Clinx never relies on an AI model&rsquo;s own confidence. Its checks can lower the trust in a value, and only a person can raise it.</p>
      <ol className="mt-8 border-l-2 border-slate-300">
        {STEPS.map(([title, who, text]) => (
          <li key={title} className="relative pb-7 pl-7 last:pb-0">
            <span aria-hidden className="absolute -left-[7px] top-2 h-3 w-3 rounded-full border-2 border-slate-50 bg-brand-600" />
            <h2 className="flex flex-wrap items-center gap-2 font-semibold">{title}
              <span className={`rounded px-2 py-0.5 text-xs font-medium ${WHO[who] ?? "bg-brand-50 text-brand-700"}`}>{who}</span>
            </h2>
            <p className="mt-1 text-slate-700">{text}</p>
          </li>
        ))}
      </ol>

      <h2 className="mt-12 text-xl font-semibold tracking-tight">AI assistants can suggest, not approve</h2>
      <p className="mt-3 text-slate-700">
        Clinx has an MCP server, so an assistant such as Claude can work with it. It has four tools: search codes, list what&rsquo;s waiting, explain a code, and suggest one.
      </p>
      <p className="mt-3 text-slate-700">
        There&rsquo;s no approve tool, but the real limit is on the server. The assistant&rsquo;s login is refused everywhere else, and it never sees patient details, file names or result values.
        A test tries that login on every other route and expects a refusal.
      </p>

      <h2 className="mt-12 text-xl font-semibold tracking-tight">What it runs on</h2>
      <p className="mt-3 text-slate-700">
        Python with FastAPI and Celery, PostgreSQL with pgvector, Next.js, Tesseract and the Claude API. This demo is only the review screens and saved results, so nothing you do here is sent anywhere.
      </p>
      <p className="mt-3"><a className="font-medium text-brand-700 underline" href={REPO}>Read the code on GitHub</a></p>
    </div>
  );
}
