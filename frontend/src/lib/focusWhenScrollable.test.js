import { test } from "node:test";
import assert from "node:assert/strict";
import { focusWhenScrollable } from "./focusWhenScrollable.js";

test("focusable only while scrolling, following box and content changes", () => {
  const observed = [];
  let notify, disconnected = false;
  globalThis.ResizeObserver = class {
    constructor(cb) { notify = cb; }
    observe(el) { observed.push(el); }
    disconnect() { disconnected = true; }
  };
  const attrs = new Map();
  const table = {};
  const node = { scrollWidth: 100, clientWidth: 200, firstElementChild: table,
    setAttribute: (k, v) => attrs.set(k, v), removeAttribute: (k) => attrs.delete(k) };
  const cleanup = focusWhenScrollable(node);
  assert.equal(attrs.has("tabindex"), false);
  assert.deepEqual(observed, [node, table]);
  node.scrollWidth = 300; notify();
  assert.equal(attrs.get("tabindex"), "0");
  node.scrollWidth = 100; notify();
  assert.equal(attrs.has("tabindex"), false);
  cleanup();
  assert.equal(disconnected, true);
  delete globalThis.ResizeObserver;
});
