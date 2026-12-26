import test from "node:test";
import assert from "node:assert/strict";
import { rememberActiveDataset, recallActiveDataset, forgetActiveDataset, sameNameSessions, describeSession } from "./activeDataset.js";

const ID = "123e4567-e89b-42d3-a456-426614174000";
const memory = () => { const m = {}; return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = v; }, removeItem: (k) => { delete m[k]; } }; };

test("active dataset survives a 'refresh' (new reader, same storage)", () => {
  const s = memory();
  rememberActiveDataset(ID, s);
  assert.equal(recallActiveDataset(s), ID);
  forgetActiveDataset(s);
  assert.equal(recallActiveDataset(s), null);
});
test("junk or tampered values are ignored", () => {
  const s = memory();
  rememberActiveDataset("../../etc/passwd", s);
  assert.equal(recallActiveDataset(s), null);
  s.setItem("sg-insight.activeDatasetId", "not-a-uuid");
  assert.equal(recallActiveDataset(s), null);
});
test("unavailable storage never throws", () => {
  const broken = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); }, removeItem() { throw new Error("denied"); } };
  rememberActiveDataset(ID, broken);
  assert.equal(recallActiveDataset(broken), null);
  forgetActiveDataset(broken);
});
test("duplicate filenames are found case-insensitively", () => {
  const list = [{ filename: "Sales.csv" }, { filename: "other.csv" }, { filename: "sales.CSV" }];
  assert.equal(sameNameSessions(list, " sales.csv ").length, 2);
  assert.equal(sameNameSessions(null, "x").length, 0);
});
test("session description shows version and pins", () => {
  const text = describeSession({ filename: "a.csv", version_count: 3, pinned_chart_count: 1, last_used_at: "2026-12-20T10:00:00Z" });
  assert.match(text, /a\.csv — v3 · 1 pinned chart · last used/);
});
