import type { DemoData } from "./store";

const files = `${import.meta.env.BASE_URL}data/`;
export const fileUrl = (name: string) => files + name;

export async function loadDemo(): Promise<DemoData> {
  const res = await fetch(fileUrl("demo.json"));
  if (!res.ok) throw new Error(`The demo's data didn't load (${res.status})`);
  return res.json();
}
