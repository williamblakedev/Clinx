const ROWS = 40;
const STEP = 10, SIZE = 7;

/** One square for every row in the test, in the order given. Nothing is rounded or sampled. */
export function Rows({ parts, label }: { parts: { count: number; colour: string }[]; label: string }) {
  const total = parts.reduce((sum, p) => sum + p.count, 0);
  let at = 0;
  const paths = parts.map((p) => {
    let d = "";
    for (const end = at + p.count; at < end; at++) d += `M${Math.floor(at / ROWS) * STEP} ${(at % ROWS) * STEP}h${SIZE}v${SIZE}h-${SIZE}z`;
    return <path key={p.colour} d={d} fill={p.colour} />;
  });
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${Math.ceil(total / ROWS) * STEP - (STEP - SIZE)} ${ROWS * STEP - (STEP - SIZE)}`} className="block w-full">
      {paths}
    </svg>
  );
}
