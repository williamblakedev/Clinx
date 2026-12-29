/** The demo must refuse what the server refuses, or it shows an app that doesn't exist. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Blocked, Conflict, createStore, type DemoData } from "../src/store.ts";

const data: DemoData = JSON.parse(readFileSync(new URL("../public/data/demo.json", import.meta.url), "utf8"));
const must = (id: string) => data.documents[id].fields.filter((f) => f.correction_required);

test("the opening example has one wrong number, and it was caught", () => {
  const wrong = data.spot.rows.filter((r) => r.read !== r.printed);
  assert.equal(wrong.length, 1);
  assert.ok(wrong[0].caught && wrong[0].issues.length > 0);
  assert.equal(data.documents.scan.fields.find((f) => f.id === wrong[0].field_id)?.value, wrong[0].read);
});

test("the hidden instruction's value is blocked", () => {
  const field = must("hidden").find((f) => f.value === data.hidden_note.to);
  assert.match(field!.issues.join(), /instruct an AI/);
  assert.ok(!data.documents.hidden.codes.some((c) => c.evidence.name === data.hidden_note.dropped));
});

test("a lost value is typed into its own row, or confirmed as missing", () => {
  const changed = structuredClone(data);
  const field = changed.documents.scan.fields.find((f) => f.json_path === "labs[0].value")!;
  Object.assign(field, { value: null, corrected_value: null, correction_required: true, issues: ["No value was read for this test"] });
  const others = changed.documents.scan.fields.filter((f) => f.correction_required && f !== field)
    .map((f) => ({ field_id: f.id, new_value: f.corrected_value, confirmed: true }));
  const store = createStore(changed);
  assert.throws(() => store.correct("scan", others, true), Blocked);
  assert.throws(() => store.correct("scan", [...others, { field_id: field.id, new_value: " " }], true), Blocked);
  const wrong = createStore(changed);
  wrong.correct("scan", [...others, { field_id: field.id, new_value: "7" }], false);
  assert.throws(() => wrong.correct("scan", [{ field_id: field.id, new_value: null }], true), Blocked);
  assert.equal(wrong.correct("scan", [{ field_id: field.id, new_value: null, confirmed: true }], true).status, "validated");
  const doc = store.correct("scan", [...others, { field_id: field.id, new_value: "11.5" }], true);
  assert.equal(doc.fields.length, changed.documents.scan.fields.length);
  assert.deepEqual([doc.status, doc.fields.find((f) => f.id === field.id)!.corrected_value], ["validated", "11.5"]);
  assert.equal(createStore(changed).correct("scan", [...others, { field_id: field.id, new_value: null, confirmed: true }], true).status, "validated");
});

test("a refused sign-off saves nothing", () => {
  const store = createStore(data);
  const [first, ...rest] = must("hidden");
  assert.ok(rest.length > 0);
  const before = store.document("hidden");
  assert.throws(() => store.correct("hidden", [{ field_id: first.id, new_value: "1" }], true), Blocked);
  assert.deepEqual(store.document("hidden"), before);
  assert.deepEqual(store.audit("hidden"), data.audit.hidden);
});

test("confirming or correcting every blocked value allows it, and a later change reopens it", () => {
  const store = createStore(data);
  const fixes = must("hidden").map((f, i) => (i ? { field_id: f.id, new_value: f.corrected_value, confirmed: true } : { field_id: f.id, new_value: "1" }));
  assert.equal(store.correct("hidden", fixes, true).status, "validated");
  assert.equal(store.correct("hidden", [{ field_id: fixes[0].field_id, new_value: "2" }], false).status, "in_review");
  assert.deepEqual(store.audit("hidden").slice(data.audit.hidden.length).map((e) => e.event_type).slice(-3), ["field.corrected", "document.reopened", "fields.saved"]);
});

test("a corrected unit undoes the approval and is recorded", () => {
  const store = createStore(data);
  const { row_path, candidates } = data.documents.letter.codes[0];
  store.decideCode("letter", { row_path, action: "approve", code: candidates[0].code, override: true });
  const unit = data.documents.letter.fields.find((f) => f.json_path === `${row_path}.unit`)!;
  const after = store.correct("letter", [{ field_id: unit.id, new_value: "made/up" }], false).codes[0];
  assert.deepEqual([after.status, after.code, after.candidates], ["not_sure", null, []]); // old checks don't fit a new unit
  assert.ok(store.audit("letter").some((e) => e.event_type === "code.reset"));
});

test("clearing a test name removes its code", () => {
  const { row_path } = data.documents.letter.codes[0];
  const name = data.documents.letter.fields.find((f) => f.json_path === `${row_path}.test_name`)!;
  const after = createStore(data).correct("letter", [{ field_id: name.id, new_value: null }], false);
  assert.ok(!after.codes.some((c) => c.row_path === row_path));
});

test("a corrected value is converted again", () => {
  const store = createStore(data);
  const [id, row_path, code, o] = Object.entries(data.choices).flatMap(([d, rows]) => Object.entries(rows).flatMap(([r, codes]) =>
    Object.entries(codes).filter(([, x]) => x.converted_value === "144" || /^\d+$/.test(x.converted_value ?? "")).map(([c, x]) => [d, r, c, x] as const)))[0];
  store.decideCode(id, { row_path, action: "approve", code, override: true });
  const field = data.documents[id].fields.find((f) => f.json_path === `${row_path}.value`)!;
  const find = () => store.document(id).codes.find((c) => c.row_path === row_path)!;
  assert.equal(find().converted_value, o.converted_value);
  store.correct(id, [{ field_id: field.id, new_value: `${o.from}0`.replace(/^(\d+)0$/, "$10") }], false);
  assert.equal(Number(find().converted_value) / Number(o.converted_value), Number(find().evidence.value) / Number(o.from));
});

test("adding the result the hidden note left out gives it codes to pick from", () => {
  const { dropped } = data.hidden_note;
  const after = createStore(data).addRow("hidden", { kind: "lab", name: dropped, value: "8.1", unit: "pmol/L" });
  const code = after.codes.at(-1)!;
  assert.deepEqual([code.evidence.name, code.status, code.candidates.length > 0], [dropped, "not_sure", true]);
});

test("a code that doesn't fit needs an override", () => {
  const store = createStore(data);
  const misfit = Object.entries(data.choices).flatMap(([id, rows]) => Object.entries(rows).flatMap(([row_path, codes]) =>
    Object.entries(codes).filter(([, o]) => o.conflicts.length).map(([code]) => ({ id, row_path, code }))))[0];
  assert.ok(misfit, "the data has no conflicting candidate to test with");
  const decision = { row_path: misfit.row_path, action: "approve", code: misfit.code } as const;
  assert.throws(() => store.decideCode(misfit.id, decision), Conflict);
  assert.equal(store.decideCode(misfit.id, { ...decision, override: true }).codes.find((c) => c.row_path === misfit.row_path)?.status, "approved");
});

test("an added row comes after the others and visitors don't share changes", () => {
  const store = createStore(data);
  const added = store.addRow("scan", { kind: "lab", name: "Sodium", value: "140", unit: "mmol/L" }).fields.filter((f) => f.is_manual);
  assert.deepEqual(added.map((f) => f.json_path), ["labs[16].test_name", "labs[16].value", "labs[16].unit"]);
  assert.ok(!createStore(data).document("scan").fields.some((f) => f.is_manual));
});
