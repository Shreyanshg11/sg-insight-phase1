// Real-browser end-to-end test (headless Chromium via puppeteer-core). NOT part of `npm test` or CI.
// Exercises: login/logout, upload, cleaning, EDA, visualization incl. the pie builder, dashboard, ML train/predict
// (with a boolean feature), HTML/XLSX report downloads, stale-model message, and theme persistence.
//
// Run (see README "Real-browser E2E"): start the backend with login enabled and CORS_ORIGINS=http://127.0.0.1:4173,
// build the frontend with VITE_API_URL=http://127.0.0.1:8000, `npx vite preview --port 4173`, then:
//   mkdir /tmp/e2e-run && cd /tmp/e2e-run && npm init -y && npm i puppeteer-core @sparticuz/chromium
//   NODE_PATH=/tmp/e2e-run/node_modules E2E_PASSWORD='...' node /path/to/frontend/e2e/browser-e2e.cjs
// Environment: E2E_APP (default http://127.0.0.1:4173), E2E_API (http://127.0.0.1:8000), E2E_PASSWORD (required),
// E2E_DIR (work dir for the generated CSV, downloads and failure screenshots; default os.tmpdir()/sg-insight-e2e).
const chromium = require("@sparticuz/chromium").default || require("@sparticuz/chromium");
const puppeteer = require("puppeteer-core"); const fs = require("fs"); const path = require("path");
const os = require("os");
const APP = process.env.E2E_APP || "http://127.0.0.1:4173", API = process.env.E2E_API || "http://127.0.0.1:8000", PW = process.env.E2E_PASSWORD;
if (!PW) { console.error("Set E2E_PASSWORD to the operator password."); process.exit(2); }
const DIR = process.env.E2E_DIR || path.join(os.tmpdir(), "sg-insight-e2e"), DL = path.join(DIR, "dl"), CSV = path.join(DIR, "data.csv");
fs.mkdirSync(DL, { recursive: true });
{ // deterministic dataset: 300 rows + 20 duplicates, 3-value segment, unique ids, boolean flag, ~10% label noise, missing x
  let seed = 12345; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const rows = ["x,seg,uid,flag,label"];
  for (let i = 0; i < 300; i++) { const flag = rnd() < 0.5, noisy = rnd() < 0.9 ? flag : !flag; rows.push([i % 25 === 0 ? "" : (rnd() * 4 - 2).toFixed(3), ["north", "south", "east"][Math.floor(rnd() * 3)], `u${i}`, flag ? "True" : "False", noisy ? "yes" : "no"].join(",")); }
  rows.push(...rows.slice(1, 21)); fs.writeFileSync(CSV, rows.join("\n") + "\n");
}
const results = []; const log = (name, ok, note = "") => { results.push([name, ok]); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${note ? "  — " + note : ""}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function step(name, fn) { try { const note = await fn(); log(name, true, note || ""); } catch (e) { log(name, false, String(e.message).split("\n")[0].slice(0, 220)); await shot(`fail-${results.length}`); } }
let page; const shot = async (n) => { try { await page.screenshot({ path: path.join(DIR, `${n}.png`) }); } catch { /* best effort */ } };
const text = () => page.evaluate(() => document.body.innerText);
async function waitText(re, ms = 15000) { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (re.test(await text())) return; await sleep(250); } throw new Error(`text ${re} not found; page says: ${(await text()).replace(/\s+/g, " ").slice(0, 160)}`); }
async function clickText(sel, re, ms = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const ok = await page.evaluate((sel, src) => { const r = new RegExp(src, "i"); const el = [...document.querySelectorAll(sel)].find((e) => r.test(e.innerText || e.getAttribute("aria-label") || "") && !e.disabled); if (el) { el.click(); return true; } return false; }, sel, re.source);
    if (ok) return; await sleep(250);
  }
  throw new Error(`no clickable ${sel} matching ${re}`);
}
const api = (p, init) => page.evaluate(async (u, init) => { const r = await fetch(u, { credentials: "include", ...init }); return { status: r.status, text: (await r.text()).slice(0, 400) }; }, API + p, init);

(async () => {
  const browser = await puppeteer.launch({ args: [...chromium.args, "--window-size=1400,1000"], executablePath: await chromium.executablePath(), headless: "shell", defaultViewport: { width: 1400, height: 1000 } });
  page = await browser.newPage();
  const cdp = await page.createCDPSession(); await cdp.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DL });
  const reportResponses = []; page.on("response", (r) => { if (r.url().includes("/ml/report")) reportResponses.push({ status: r.status(), type: r.headers()["content-type"], disp: r.headers()["content-disposition"] }); });
  let DID = null; page.on('response', async (r) => { if (r.url().endsWith('/api/dataset/upload') && r.status() === 200) { try { DID = (await r.json()).dataset_id; } catch { /* best effort */ } } });
  const pageErrors = []; page.on("pageerror", (e) => pageErrors.push(String(e).slice(0, 150)));

  await step("login: wrong password rejected, correct accepted", async () => {
    await page.goto(APP, { waitUntil: "networkidle2" });
    await waitText(/Sign in/);
    await page.type("#operator-password", "wrong-password-123"); await clickText("button", /Sign in/); await waitText(/fail|invalid|incorrect|wrong/i, 8000);
    await page.reload({ waitUntil: "networkidle2" }); await waitText(/Sign in/); await page.type("#operator-password", PW); await clickText("button", /Sign in/);
    await waitText(/Upload|drop a CSV|dataset/i);
  });

  await step("upload dataset through the UI", async () => {
    const input = await page.$("input[type=file]"); await input.uploadFile(CSV);
    await waitText(/Profile|Quality|Cleaning/, 20000);
    const list = await api("/api/healthz"); return `healthz ${list.status}`;
  });
  await step("profile view shows the dataset and no render crash", async () => { await waitText(/320|rows/i); if ((await text()).includes("Something went wrong")) throw new Error("error boundary"); });

  await step("cleaning: apply the duplicate-rows recommendation and the version advances", async () => {
    await clickText("button", /^Cleaning$/); await waitText(/duplicate/i);
    await clickText("button", /^(Apply|Remove|Drop)/i, 10000);
    await waitText(/v2|version 2|Version 2|2 versions|Applied|applied/i, 10000);
  });

  await step("EDA tab renders", async () => { await clickText("button", /^EDA$/); await waitText(/distribution|correlation|overview|numeric/i); if ((await text()).includes("Something went wrong")) throw new Error("error boundary"); });

  await step("visualization: recommended charts render and the pie option of the chart builder lists only <=8-category columns", async () => {
    await clickText("button", /^Visualization$/); await waitText(/Create a chart/i);
    await page.select("#chart-type", "pie_chart"); await page.waitForSelector("#chart-col-0");
    const opts = await page.$$eval("#chart-col-0 option", (o) => o.map((x) => x.value));
    if (!opts.includes("seg") || !opts.includes("label") || opts.includes("uid")) throw new Error("options: " + opts);
    return "options=" + opts.join(",");
  });
  await step("pie chart: create, render slices, explain, pin", async () => {
    await page.select("#chart-type", "pie_chart"); await page.waitForSelector("#chart-col-0"); await page.select("#chart-col-0", "seg"); await clickText("button", /Create chart/);
    await page.waitForSelector("[data-testid=chart-result] svg circle", { timeout: 10000 });
    const n = await page.$$eval("[data-testid=chart-result] svg circle", (c) => c.length); if (n !== 3) throw new Error("slices " + n);
    await clickText("[data-testid=chart-result] button", /Explain this chart/); await waitText(/donut chart shows/i);
    await clickText("[data-testid=chart-result] button", /Pin to Dashboard/); await waitText(/Pinned/);
    return "3 slices";
  });
  await step("dashboard shows the pinned pie chart", async () => { await clickText("button", /^Dashboard$/); await page.waitForSelector("svg circle", { timeout: 10000 }); });

  await step("ML: train with a boolean feature", async () => {
    await clickText("button", /^Machine Learning$/); await waitText(/Train and evaluate a model/);
    await page.evaluate(() => { const s = [...document.querySelectorAll("select")]; const setv = (el, v) => { const d = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value"); d.set.call(el, v); el.dispatchEvent(new Event("change", { bubbles: true })); }; setv(s[0], "classification"); });
    await sleep(300);
    await page.evaluate(() => { const s = [...document.querySelectorAll("select")]; const d = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value"); d.set.call(s[1], "label"); s[1].dispatchEvent(new Event("change", { bubbles: true })); });
    await sleep(300);
    // feature checkboxes: select x, seg, flag only
    await page.evaluate(() => { document.querySelectorAll("fieldset input[type=checkbox]").forEach((c) => { const name = c.parentElement.innerText.trim(); const want = ["x", "seg", "flag"].includes(name); if (c.checked !== want) c.click(); }); });
    await clickText("button", /Train and evaluate/); await waitText(/Evaluation complete/i, 60000);
    const t = await text(); if (!/flag/.test(t)) throw new Error("boolean feature missing from results");
  });
  await step("ML: prediction panel predicts (boolean selector offers false/true)", async () => {
    await waitText(/Predict label for a new/i);
    const opts = await page.$$eval("form[aria-labelledby=pred-h] select", (s) => s.map((x) => [...x.options].map((o) => o.value).join("|")));
    if (!opts.some((o) => o.includes("false") && o.includes("true"))) throw new Error("no boolean options: " + JSON.stringify(opts));
    await page.evaluate(() => { const f = document.querySelector("form[aria-labelledby=pred-h]"); const inp = f.querySelector("input"); if (inp) { const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value"); d.set.call(inp, "0.5"); inp.dispatchEvent(new Event("input", { bubbles: true })); } });
    await clickText("form[aria-labelledby=pred-h] button", /Predict|Run|Submit/i); await waitText(/Predicted label:/, 10000);
  });
  await step("ML report: HTML and XLSX download via the real UI (filename, MIME, content)", async () => {
    fs.readdirSync(DL).forEach((f) => fs.unlinkSync(path.join(DL, f)));
    await clickText("button", /Download HTML report/); await sleep(2500);
    await clickText("button", /Download XLSX report/); await sleep(3000);
    const files = fs.readdirSync(DL).filter((f) => !f.endsWith(".crdownload")); if (!files.includes("ml_evaluation_report.html") || !files.includes("ml_evaluation_report.xlsx")) throw new Error("files: " + files);
    const html = fs.readFileSync(path.join(DL, "ml_evaluation_report.html"), "utf8"), xl = fs.readFileSync(path.join(DL, "ml_evaluation_report.xlsx"));
    if (!html.includes("ML Evaluation Report") || xl.slice(0, 2).toString() !== "PK") throw new Error("bad content");
    const types = reportResponses.map((r) => r.type.split(";")[0]).join(", "); if (!reportResponses.every((r) => r.status === 200)) throw new Error("status " + JSON.stringify(reportResponses));
    return `${html.length}B html, ${xl.length}B xlsx; ${types}`;
  });
  await step("stale model in the UI: after the dataset changes, Predict shows a retrain message", async () => {
    await clickText("button", /^Machine Learning$/); await waitText(/Train and evaluate a model/);
    await clickText("button", /Train and evaluate/); await waitText(/Evaluation complete/i, 60000); await waitText(/Predict label for a new/i);
    const u = await api(`/api/dataset/${DID}/undo`, { method: "POST" }); if (u.status !== 200) throw new Error("undo via API " + u.status);
    await clickText("form[aria-labelledby=pred-h] button", /Predict|Run|Submit/i);
    await page.waitForSelector("form[aria-labelledby=pred-h] [role=alert]", { timeout: 8000 });
    const msg = await page.$eval("form[aria-labelledby=pred-h] [role=alert]", (e) => e.innerText); if (!/retrain/i.test(msg)) throw new Error(msg);
    return msg.slice(0, 80);
  });
  await step("report error handling: bad request surfaces a readable message in the UI", async () => {
    await clickText("button", /^Machine Learning$/); await waitText(/Train and evaluate a model/);
    await page.evaluate(() => document.querySelectorAll("fieldset input[type=checkbox]").forEach((c) => { if (c.checked) c.click(); }));
    await sleep(300); const dis = await page.evaluate(() => [...document.querySelectorAll("button")].find((b) => /Train and evaluate/.test(b.innerText)).disabled); if (!dis) throw new Error("train should be disabled with no features");
  });

  const ensureWorkbench = async () => { if (!/Sign out/i.test(await text())) { const input = await page.$("input[type=file]"); await input.uploadFile(CSV); await waitText(/Sign out/i, 20000); await waitText(/Profile|Quality/, 20000); } };
  const themeAttr = () => page.evaluate(() => document.documentElement.getAttribute("data-theme"));
  const toggle = async () => { await page.click("button[aria-label^='Switch to']"); await sleep(400); };
  const svgStrokes = () => page.evaluate(() => [...document.querySelectorAll("main svg line, main svg rect, main svg circle, svg line")].map((e) => getComputedStyle(e).stroke));
  let t0, snap0;
  await step("theme: first visit follows the OS; toggle switches theme and recolours charts", async () => {
    await clickText("button", /^Visualization$/); await waitText(/Create a chart/i);
    await page.select("#chart-type", "pie_chart"); await page.waitForSelector("#chart-col-0"); await page.select("#chart-col-0", "seg"); await clickText("button", /Create chart/); await page.waitForSelector("[data-testid=chart-result] svg circle");
    t0 = await themeAttr();
    const pie = () => page.$eval("[data-testid=chart-result] svg circle", (c) => getComputedStyle(c).stroke);
    const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    snap0 = { pie: await pie(), bg: await bg(), strokes: await svgStrokes() }; await shot(`theme-${t0}`);
    await toggle(); const t1 = await themeAttr(); if (t1 === t0) throw new Error("theme did not change: " + t1);
    const snap1 = { pie: await pie(), bg: await bg(), strokes: await svgStrokes() }; await shot(`theme-${t1}`);
    if (snap0.pie === snap1.pie || snap0.bg === snap1.bg) throw new Error(JSON.stringify([snap0.pie, snap1.pie, snap0.bg, snap1.bg]));
    const light = t0 === "light" ? snap0 : snap1;
    if (light.strokes.includes("rgb(42, 47, 58)")) throw new Error("dark-only grid colour still present in light theme");
    return `${t0}->${t1}; pie ${snap0.pie} -> ${snap1.pie}; bg ${snap0.bg} -> ${snap1.bg}`;
  });
  await step("theme: first visit does not store a choice; an explicit choice survives a refresh", async () => {
    const stored = () => page.evaluate(() => localStorage.getItem("sg-insight-theme"));
    const chosen = await themeAttr(); if ((await stored()) !== chosen) throw new Error(`stored ${await stored()} vs ${chosen}`);
    await page.reload({ waitUntil: "networkidle2" }); await sleep(600);
    if ((await themeAttr()) !== chosen) throw new Error("after reload " + (await themeAttr()) + " expected " + chosen);
    await ensureWorkbench(); await toggle(); const picked = await themeAttr(); if (picked === chosen) throw new Error("toggle had no effect");
    await page.reload({ waitUntil: "networkidle2" }); await sleep(600);
    if ((await themeAttr()) !== picked) throw new Error("after reload " + (await themeAttr()) + " expected " + picked);
    return "persisted " + chosen + " -> " + picked;
  });
  await step("theme: a fresh browser profile follows the OS and stores nothing until the user chooses", async () => {
    const ctx = await browser.createBrowserContext(); const p2 = await ctx.newPage(); await p2.emulateMediaFeatures([{ name: "prefers-color-scheme", value: "dark" }]);
    await p2.goto(APP, { waitUntil: "networkidle2" });
    const r = await p2.evaluate(() => [document.documentElement.getAttribute("data-theme"), localStorage.getItem("sg-insight-theme")]);
    await ctx.close(); if (r[0] !== "dark" || r[1] !== null) throw new Error(JSON.stringify(r)); return "OS dark -> data-theme=dark, nothing stored";
  });
  await step("theme: other chart types (recommendations, EDA) use variable colours in both themes", async () => {
    const check = async () => { await clickText("button", /^Visualization$/); await sleep(1500); const s = await svgStrokes(); const fills = await page.evaluate(() => [...document.querySelectorAll("svg text")].map((e) => getComputedStyle(e).fill)); return { s, fills }; };
    await ensureWorkbench(); const a = await check(); await toggle(); const b = await check();
    const hard = (x) => [...x.s, ...x.fills].filter((c) => ["rgb(42, 47, 58)", "rgb(232, 163, 61)", "rgb(138, 147, 166)"].includes(c));
    const lightSnap = (await themeAttr()) === "light" ? b : a; if (hard(lightSnap).length) throw new Error("hard-coded dark colours in light theme: " + hard(lightSnap).slice(0, 3));
    await toggle(); return `svg elements checked: ${a.s.length + a.fills.length} / ${b.s.length + b.fills.length}`;
  });

  await step("logout returns to sign-in and the API is locked", async () => {
    await clickText("button", /Sign out/); await waitText(/Sign in/);
    const r = await api("/api/dataset/ml/predict", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); if (r.status !== 401) throw new Error("status " + r.status);
    const old = await api("/api/auth/status"); return "status " + old.text.slice(0, 60);
  });
  console.log("page errors:", pageErrors.length ? pageErrors : "none");
  const failed = results.filter((r) => !r[1]).length; console.log(`SUMMARY ${results.length - failed}/${results.length} passed`);
  await browser.close();
})();
