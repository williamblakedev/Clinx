import codes from "../../backend/benchmarks/locked-result.json";
import sonnet from "../../backend/benchmarks/scan-test-sonnet.json";
import recheck from "../../backend/benchmarks/scan-recheck-result.json";
import test from "../../backend/benchmarks/scan-test-result.json";
import validation from "../../backend/benchmarks/scan-validation-result.json";
import { Curve } from "./Curve";
import { REPO } from "./main";

const rule = test.rules["fixed, certainty 80+"];
const now = recheck.rules["fixed, certainty 80+"];
const withModel = sonnet.rules["fixed, certainty 80+"];
const mimic = codes.sets.MIMIC;
const n = (x: number) => x.toLocaleString("en-NZ");
const pc = (x: number, digits = 0) => `${(100 * x).toFixed(digits)}%`;

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
      <div className="mt-3 max-w-3xl space-y-3 text-slate-700">{children}</div>
    </section>
  );
}

export function Results() {
  return (
    <div>
      <h1 className="max-w-3xl text-3xl font-semibold tracking-tight">How often is it wrong without telling you?</h1>
      <p className="mt-3 max-w-3xl text-slate-600">
        Accuracy hides the mistakes that matter most: the wrong values nobody was asked to check. So Clinx counts those, next to how much it lets through.
      </p>
      <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:max-w-3xl">
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <p className="text-4xl font-semibold tabular-nums">{rule.wrong} of {n(rule.skipped)}</p>
          <p className="mt-1 text-sm text-slate-600">rows that skipped review had anything wrong. With 95% confidence, the true rate is under {pc(rule.high, 2)}, if rows are independent.</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <p className="text-4xl font-semibold tabular-nums">{pc(rule.skipped / rule.rows)}</p>
          <p className="mt-1 text-sm text-slate-600">of {n(rule.rows)} rows skipped review. A person had to check the rest.</p>
        </div>
      </div>
      <p className="mt-3 max-w-3xl text-sm text-slate-600">
        From {test.reports} synthetic scans with fonts and damage that weren&rsquo;t used for tuning. <strong className="font-semibold">No real scan has been tested.</strong>{" "}
        The rule was tightened once after this test. On the same scans, the current code lets {n(now.skipped)} rows through ({Math.round((100 * now.skipped) / now.rows)}%), with {now.wrong} wrong. Counting single values, {recheck.fields_not_flagged.wrong} of {n(recheck.fields_not_flagged.fields)} that weren&rsquo;t flagged was wrong, in a row that went to review for another reason. The chart below uses the tighter rule.
      </p>

      <Section title="Why a confidence score isn’t enough">
        <p>
          Text recognition gives every word a score. Trusting that score alone let {validation.rules["certainty only, certainty 80+"].wrong} wrong rows through
          at the setting Clinx uses. Asking for two readings that agree cut it to {validation.rules["two reads, certainty 80+"].wrong}. Checking the decimal places
          against the normal range as well cut it to {validation.rules["two reads + decimals, certainty 80+"].wrong}.
        </p>
      </Section>
      <Curve rules={validation.rules} reports={validation.reports} />

      <Section title="Finding the right lab code">
        <p>
          Labs name the same test in different ways, so Clinx suggests a standard LOINC code for each result. On {mimic.keyword.n} test names from a US hospital,
          kept aside until the end, keyword search put the right code first {pc(mimic.keyword.top1.hits / mimic.keyword.n)} of the time. Clinx got {pc(mimic.model.right / mimic.keyword.n)}.
        </p>
        <p>It was also wrong on {mimic.model.wrong} of those {mimic.keyword.n}, so a person approves every code. Nothing is coded automatically until someone has approved that name, unit and specimen.</p>
      </Section>

      <Section title="What these numbers don’t show">
        <ul className="list-disc space-y-2 pl-5">
          <li><strong className="font-semibold">Real documents.</strong> Every report was generated. Real ones have layouts and damage we didn&rsquo;t think of.</li>
          <li>
            <strong className="font-semibold">The AI model on scans.</strong> The {test.reports} scans were read by a stand-in that copies the recognised text, so they test the checks, not the model.
            With Claude Sonnet 5.6, only {sonnet.reports} scans were scored before the API credit ran out: {withModel.skipped} of {withModel.rows} rows skipped review and {withModel.wrong} were wrong.
          </li>
          <li><strong className="font-semibold">Missed rows.</strong> The stand-in didn&rsquo;t find {n(test.not_read)} of the {n(rule.rows)} rows at all. They don&rsquo;t count as silent errors, but a reviewer has to notice them.</li>
          <li><strong className="font-semibold">Shadowed pages.</strong> Clinx is little help there: {test.damage.shadow.skipped} of {n(test.damage.shadow.rows)} rows skipped review.</li>
          <li><strong className="font-semibold">Time saved.</strong> Nobody has timed reviews with and without Clinx yet.</li>
          <li><strong className="font-semibold">New Zealand and UK test names.</strong> A qualified person hasn&rsquo;t checked our answers, so there&rsquo;s no score here.</li>
        </ul>
      </Section>

      <Section title="Check them yourself">
        <p>
          The free checks run offline with no API key: <code className="rounded bg-slate-200 px-1.5 py-0.5 text-sm">./scripts/check.sh</code>.
          They replay saved model replies, plant errors to prove they get caught, and fail if silent errors go up. The scan test has its own command, because it needs macOS and Tesseract. The{" "}
          <a className="text-brand-700 underline" href={`${REPO}#results`}>README</a> has the rest.
        </p>
      </Section>
    </div>
  );
}
