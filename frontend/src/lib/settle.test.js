import { test } from "node:test";
import assert from "node:assert/strict";
import { settle } from "./settle.js";

const run = (action) => new Promise((done) => {
  const seen = [];
  settle(action, { onSuccess: (v) => seen.push(["ok", v]), onError: (m) => seen.push(["error", m]),
    onDone: () => done(seen), fallback: "Check the title and description." });
});

test("feedback submit/update success", async () => {
  assert.deepEqual(await run(async () => "id-1"), [["ok", "id-1"]]);
});

test("rejections, synchronous throws and non-Error reasons are all handled", async () => {
  assert.deepEqual(await run(() => Promise.reject(new Error("nope"))), [["error", "nope"]]);
  assert.deepEqual(await run(() => { throw new Error("sync"); }), [["error", "sync"]]);
  assert.deepEqual(await run(() => Promise.reject(null)), [["error", "Check the title and description."]]);
});
