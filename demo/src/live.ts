/** Talks to the upload service (backend/app/live). Without VITE_LIVE_URL the page isn't offered at all. */
import type { DocumentDetail } from "../../frontend/lib/types";

export const LIVE_URL: string = (import.meta.env.VITE_LIVE_URL ?? "").replace(/\/$/, "");

export interface Status { open: boolean; why: string | null; pages: number; bytes: number; puzzle?: string; bits?: number }
export interface Answer { document: DocumentDetail; pictures: string[]; characters: number; chunks: number }

/** A limit was reached: nothing is wrong with the file, and the saved reports still work. */
export class Limit extends Error {}

export async function getStatus(): Promise<Status> {
  const res = await fetch(`${LIVE_URL}/status`);
  if (!res.ok) throw new Error("The live reader isn't answering.");
  return res.json();
}

/** Finds the number the service asks for: about a second of work, which is nothing for a visitor and a lot for a flood. */
export async function solve(puzzle: string, bits: number): Promise<string> {
  const encoder = new TextEncoder();
  for (let n = 0; ; n += 256) {
    const tries = Array.from({ length: 256 }, (_, i) => `${puzzle}.${n + i}`);
    const hashes = await Promise.all(tries.map((t) => crypto.subtle.digest("SHA-256", encoder.encode(t))));
    const hit = hashes.findIndex((h) => new DataView(h).getUint32(0) >>> (32 - bits) === 0);
    if (hit >= 0) return tries[hit];
  }
}

export async function readReport(file: File): Promise<Answer> {
  const status = await getStatus();
  if (!status.open || !status.puzzle) throw new Limit(status.why ?? "Live reading is closed.");
  const res = await fetch(`${LIVE_URL}/read`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream", "X-Fictional": "yes", "X-Answer": await solve(status.puzzle, status.bits!) },
    body: file,
  });
  const answer = await res.json().catch(() => null);
  if (res.status === 429 || res.status === 503) throw new Limit(answer?.why ?? "Live reading is closed for now.");
  if (!res.ok || !answer) throw new Error(answer?.why ?? "The live reader stopped before it finished.");
  return answer;
}
