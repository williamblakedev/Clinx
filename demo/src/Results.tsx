import codes from "../../backend/benchmarks/locked-result.json";
import sonnet from "../../backend/benchmarks/scan-test-sonnet.json";
import recheck from "../../backend/benchmarks/scan-recheck-result.json";
import test from "../../backend/benchmarks/scan-test-result.json";
import validation from "../../backend/benchmarks/scan-validation-result.json";
import { Curve } from "./Curve";
import { REPO } from "./main";
import { Rows } from "./Rows";

const rule = test.rules["fixed, certainty 80+"];
const now = recheck.rules["fixed, certainty 80+"];
const withModel = sonnet.rules["fixed, certainty 80+"];
const mimic = codes.sets.MIMIC;
const n = (x: number) => x.toLocaleString("en-NZ");
const pc = (x: number, digits = 0) => `${(100 * x).toFixed(digits)}%`;

const PASSED = "#ece6da", CHECKED = "#6b6458", MISSED = "#2f2a24";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-20 grid gap-x-12 gap-y-4 border-t border-rule pt-8 lg:grid-cols-[18rem_1fr]">
      <h2 className="heading text-2xl">{title}</h2>
      <div className="prose-body max-w-[42rem] space-y-4">{children}</div>
    </section>
  );
}

function Key({ colour, count, children }: { colour: string; count: number; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span aria-hidden className="mt-1.5 h-3 w-3 shrink-0 border border-rule-strong" style={{ background: colour }} />
      <span><span className="font-semibold tabular-nums text-ink">{n(count)}</span> {children}</span>
    </li>
  );
}

export function Results() {
  const checked = rule.rows - rule.skipped - test.not_read;
  return (
    <div>
      <h1 className="display max-w-[17ch] text-[clamp(2.5rem,1.5rem+4.2vw,5.25rem)]">How often is it wrong without telling you?</h1>
      <p className="prose-body mt-5 max-w-[40rem]">
        An accuracy score hides the mistakes that matter most: wrong values that nobody was asked to check. So Clinx counts those, and how much it lets through.
      </p>

      <figure className="mt-14">
        <figcaption className="heading max-w-[34ch] text-2xl sm:text-3xl">
          {rule.wrong === 0 ? "None" : rule.wrong} of the {n(rule.skipped)} rows that skipped review had anything wrong.
        </figcaption>
        <div className="mt-7">
          <Rows label={`One square per row. ${n(rule.skipped)} skipped review with ${rule.wrong} wrong, ${n(checked)} went to a person and ${n(test.not_read)} were not found.`}
            parts={[{ count: rule.skipped, colour: PASSED }, { count: checked, colour: CHECKED }, { count: test.not_read, colour: MISSED }]} />
        </div>
        <ul className="mt-5 grid gap-x-10 gap-y-3 text-ink-2 md:grid-cols-3">
          <Key colour={PASSED} count={rule.skipped}>skipped review ({pc(rule.skipped / rule.rows)}). {rule.wrong} were wrong.</Key>
          <Key colour={CHECKED} count={checked}>went to a person to check.</Key>
          <Key colour={MISSED} count={test.not_read}>weren&rsquo;t found at all, so a reviewer has to notice them.</Key>
        </ul>
      </figure>
      <div className="prose-body mt-10 max-w-[42rem] space-y-4">
        <p>
          Each square is a row from one of {test.reports} synthetic scans, with fonts and damage that weren&rsquo;t used for tuning. <strong className="font-medium text-ink">No real scan has been tested.</strong>{" "}
          With 95% confidence the true rate is under {pc(rule.high, 2)}, if rows are independent.
        </p>
        <p>
          The rule was tightened once after this test. On the same scans, the current code lets {n(now.skipped)} rows through ({Math.round((100 * now.skipped) / now.rows)}%), with {now.wrong} wrong.
          Counting single values, {recheck.fields_not_flagged.wrong} of {n(recheck.fields_not_flagged.fields)} that weren&rsquo;t flagged was wrong, in a row that went to review for another reason.
        </p>
      </div>

      <Section title="Why a confidence score isn’t enough">
        <p>
          Text recognition gives every word a score. Trusting that score alone let {validation.rules["certainty only, certainty 80+"].wrong} wrong rows through
          at the setting Clinx uses. Asking for two readings that agree cut it to {validation.rules["two reads, certainty 80+"].wrong}. Checking the decimal places
          against the normal range as well cut it to {validation.rules["two reads + decimals, certainty 80+"].wrong}.
        </p>
        <p>This chart uses the tightened rule, on the scans used for tuning.</p>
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
        <ul className="space-y-4">
          <li><strong className="font-medium text-ink">Real documents.</strong> Every report was generated. Real ones have layouts and damage we didn&rsquo;t think of.</li>
          <li>
            <strong className="font-medium text-ink">The AI model on scans.</strong> The {test.reports} scans were read by a stand-in that copies the recognised text, so they test the checks, not the model.
            With Claude Sonnet 5.6, only {sonnet.reports} scans were scored before the API credit ran out: {withModel.skipped} of {withModel.rows} rows skipped review and {withModel.wrong} were wrong.
          </li>
          <li><strong className="font-medium text-ink">Shadowed pages.</strong> Clinx is little help there: {test.damage.shadow.skipped} of {n(test.damage.shadow.rows)} rows skipped review.</li>
          <li><strong className="font-medium text-ink">Time saved.</strong> Nobody has timed reviews with and without Clinx yet.</li>
          <li><strong className="font-medium text-ink">New Zealand and UK test names.</strong> A qualified person hasn&rsquo;t checked our answers, so there&rsquo;s no score here.</li>
        </ul>
      </Section>

      <Section title="Check them yourself">
        <p>
          The free checks run offline with no API key: <code className="font-mono text-[0.9em] text-ink">./scripts/check.sh</code>.
          They replay saved model replies, plant errors to prove they get caught, and fail if silent errors go up. The scan test has its own command, because it needs macOS and Tesseract. The{" "}
          <a className="link" href={`${REPO}#results`}>README</a> has the rest.
        </p>
      </Section>
    </div>
  );
}
