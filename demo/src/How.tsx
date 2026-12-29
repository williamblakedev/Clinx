import { LIVE_URL } from "./live";
import { REPO } from "./main";

const STEPS: [string, string, string][] = [
  ["Read the page", "Code", "Text and its position come from the PDF. A scan goes through text recognition twice, prepared differently each time."],
  ["Pull out the results", "AI model", "Claude returns each value with the exact words it came from. Code works out where they are on the page, not the model."],
  ["Check the evidence", "Code", "The words must be on the page, and the value, unit and date must be in those words. Common wordings that give orders to an AI are caught here too, but unusual ones can get past."],
  ["Suggest a lab code", "Search, then AI model", "Search finds up to 20 LOINC codes. The model picks a number from that list or says it isn’t sure, so it can’t make up a code."],
  ["Ask a person", "Person", "Anything doubtful goes to a reviewer, with the place marked on the page. Approving a report takes a second person: nobody can approve their own review."],
  ["Export", "Code", "Approved data leaves as JSON, CSV or FHIR. Every change is in a log that shows if anyone has altered it."],
];

export function How() {
  return (
    <div>
      <h1 className="display max-w-[24ch] text-[clamp(2.5rem,1.5rem+4.2vw,5.25rem)]">What happens to a report</h1>
      <p className="prose-body mt-5 max-w-[40rem]">
        Clinx never relies on an AI model&rsquo;s own confidence. Its checks can lower the trust in a value, and only a person can raise it.
      </p>
      <ol className="mt-14 border-b border-rule">
        {STEPS.map(([title, who, text]) => (
          <li key={title} className="grid gap-x-12 gap-y-2 border-t border-rule py-7 md:grid-cols-[18rem_1fr_12rem]">
            <h2 className="heading text-xl">{title}</h2>
            <p className="prose-body max-w-[42rem]">{text}</p>
            <p className="text-sm text-ink-3 md:pt-1 md:text-right"><span className="md:sr-only">Done by: </span>{who}</p>
          </li>
        ))}
      </ol>

      <section className="mt-20 grid gap-x-12 gap-y-4 lg:grid-cols-[18rem_1fr]">
        <h2 className="heading text-2xl">AI assistants can suggest, not approve</h2>
        <div className="prose-body max-w-[42rem] space-y-4">
          <p>
            Clinx has an MCP server, so an assistant such as Claude can work with it. It has four tools: search codes, list what&rsquo;s waiting, explain a code, and suggest one.
          </p>
          <p>
            There&rsquo;s no approve tool, but the real limit is on the server. The assistant&rsquo;s login is refused everywhere else, and it never sees patient details, file names or result values.
            A test tries that login on every other route and expects a refusal.
          </p>
        </div>
      </section>

      <section className="mt-16 grid gap-x-12 gap-y-4 border-t border-rule pt-8 lg:grid-cols-[18rem_1fr]">
        <h2 className="heading text-2xl">What it runs on</h2>
        <div className="prose-body max-w-[42rem] space-y-4">
          <p>
            Python with FastAPI and Celery, PostgreSQL with pgvector, Next.js, Tesseract and the Claude API. {LIVE_URL
              ? <>The example reports are saved results, so nothing you do with them is sent anywhere. Only <a className="link" href="#/try">your own report</a> is read live.</>
              : "This demo is only the review screens and saved results, so nothing you do here is sent anywhere."}
          </p>
          <p><a className="link" href={REPO}>Read the code on GitHub</a></p>
        </div>
      </section>
    </div>
  );
}
