import Link from "next/link";

export default function NotFound() {
  return (
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Page not found</h1>
      <p className="prose-body mt-5">
        Nothing is at this address. <Link href="/" className="link">Go to your documents</Link>
      </p>
    </div>
  );
}
