import { test } from "node:test";
import assert from "node:assert/strict";
import { parseInline, parseMarkdown } from "./markdown.js";

const table = (md) => parseMarkdown(md).find((b) => b.type === "table");

test("attrition by job_role table", () => {
  const t = table("### attrition by job_role\n\n| job_role | Rows | attrition = No | attrition = Yes |\n|---|---|---|---|\n| Manager | 103 | 83 (80.58%) | 20 (19.42%) |\n\nMethod: row counts.");
  assert.deepEqual(t.header, ["job_role", "Rows", "attrition = No", "attrition = Yes"]);
  assert.deepEqual(t.rows, [["Manager", "103", "83 (80.58%)", "20 (19.42%)"]]);
});

test("overtime comparison table", () => {
  const t = table("| overtime | Rows | attrition = No | attrition = Yes |\n|---|---|---|---|\n| No | 284 | 230 (80.99%) | 54 (19.01%) |\n| Yes | 118 | 97 (82.20%) | 21 (17.80%) |");
  assert.equal(t.rows.length, 2);
});

test("satisfaction statistics table", () => {
  const t = table("| attrition | Rows | Valid | Missing | Mean | Median | Std | Min | Max |\n|---|---|---|---|---|---|---|---|---|\n| Yes | 75 | 71 | 4 | 2.9014 | 3 | 1.4358 | 1 | 5 |");
  assert.equal(t.header.length, 9);
  assert.equal(t.rows[0][4], "2.9014");
});

test("department raw labels are preserved", () => {
  const t = table("| department | Rows |\n|---|---:|\n| sales | 16 |\n| 'marketing ' | 9 |\n| R\\|D | 1 |");
  assert.deepEqual(t.rows.map((r) => r[0]), ["sales", "'marketing '", "R|D"]);
  assert.equal(t.align[1], "right");
});

test("headings, lists, code and paragraphs", () => {
  const types = parseMarkdown("## T\n\ntext\nmore\n\n- a\n- b\n\n1. c\n\n```\nx | y\n```").map((b) => b.type);
  assert.deepEqual(types, ["heading", "paragraph", "list", "list", "code"]);
});

test("inline formatting keeps snake_case and treats HTML as text", () => {
  assert.deepEqual(parseInline("**Overall** `job_role` satisfaction_score").map((p) => p.type),
    ["strong", "text", "code", "text"]);
  assert.equal(parseInline("_Computed from employee_attrition.csv._")[0].text, "Computed from employee_attrition.csv.");
  assert.deepEqual(parseInline("<img src=x onerror=alert(1)>"), [{ type: "text", text: "<img src=x onerror=alert(1)>" }]);
});
