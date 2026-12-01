import test from "node:test";
import assert from "node:assert/strict";
import { resolveTheme, nextTheme } from "./theme.js";

test("stored choice wins over OS preference", () => {
  assert.equal(resolveTheme("light", true), "light");
  assert.equal(resolveTheme("dark", false), "dark");
});
test("falls back to OS preference, ignoring junk values", () => {
  assert.equal(resolveTheme(null, true), "dark");
  assert.equal(resolveTheme("purple", false), "light");
});
test("toggle flips the theme", () => {
  assert.equal(nextTheme("dark"), "light");
  assert.equal(nextTheme("light"), "dark");
});

// ---- persistence / refresh behaviour with stubbed browser globals ----
import { applyTheme, loadTheme } from "./theme.js";

function stubBrowser({ stored = {}, prefersDark = true, storageThrows = false } = {}) {
  const store = { ...stored };
  const attrs = {};
  globalThis.localStorage = {
    getItem: (k) => { if (storageThrows) throw new Error("denied"); return k in store ? store[k] : null; },
    setItem: (k, v) => { if (storageThrows) throw new Error("denied"); store[k] = String(v); },
  };
  globalThis.document = { documentElement: { setAttribute: (k, v) => { attrs[k] = v; } } };
  globalThis.matchMedia = () => ({ matches: prefersDark });
  return { store, attrs };
}

test("chosen theme is saved, applied to <html>, and survives a simulated refresh", () => {
  const first = stubBrowser({ prefersDark: true });
  assert.equal(loadTheme(), "dark");                     // first visit follows the OS
  applyTheme("light");
  assert.equal(first.attrs["data-theme"], "light");
  const refreshed = stubBrowser({ stored: first.store, prefersDark: true });   // new page load, same storage
  assert.equal(loadTheme(), "light");                    // explicit choice beats the OS preference
  applyTheme(loadTheme());
  assert.equal(refreshed.attrs["data-theme"], "light");
});

test("unavailable storage never throws and still applies the theme", () => {
  const b = stubBrowser({ storageThrows: true, prefersDark: false });
  assert.equal(loadTheme(), "light");
  assert.doesNotThrow(() => applyTheme("dark"));
  assert.equal(b.attrs["data-theme"], "dark");
});

test("a corrupted stored value falls back to the OS preference", () => {
  stubBrowser({ stored: { "sg-insight-theme": "<script>" }, prefersDark: true });
  assert.equal(loadTheme(), "dark");
});

test("the initial OS-derived theme is applied but not saved as a user choice", () => {
  const b = stubBrowser({ prefersDark: true });
  applyTheme(loadTheme(), false);
  assert.equal(b.attrs["data-theme"], "dark");
  assert.deepEqual(b.store, {});                          // nothing persisted by merely visiting
  const later = stubBrowser({ stored: b.store, prefersDark: false });
  assert.equal(loadTheme(), "light");                     // so a changed OS preference is still followed
  applyTheme("dark");                                      // an explicit choice is saved
  assert.equal(later.store["sg-insight-theme"], "dark");
});
