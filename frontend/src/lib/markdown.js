// Small Markdown-to-blocks parser for Copilot replies. It returns plain data (never HTML), so React escapes all text.
const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*(\d+)[.)]\s+(.*)$/;
const FENCE = /^\s*```/;
const SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

export function splitRow(line) {
  const cells = [""];
  const text = line.trim();
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "\\" && text[i + 1] === "|") cells[cells.length - 1] += text[++i];
    else if (text[i] === "|") cells.push("");
    else cells[cells.length - 1] += text[i];
  }
  if (text.startsWith("|")) cells.shift();
  if (text.endsWith("|") && !text.endsWith("\\|")) cells.pop();
  return cells.map((c) => c.trim());
}

const isTableStart = (lines, i) =>
  lines[i].includes("|") && lines[i + 1]?.includes("|") && SEPARATOR.test(lines[i + 1]) &&
  splitRow(lines[i]).length === splitRow(lines[i + 1]).length;

const startsBlock = (lines, i) =>
  HEADING.test(lines[i]) || BULLET.test(lines[i]) || NUMBERED.test(lines[i]) || FENCE.test(lines[i]) || isTableStart(lines, i);

export function parseMarkdown(source) {
  const lines = String(source ?? "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (FENCE.test(line)) {
      const code = [];
      for (i++; i < lines.length && !FENCE.test(lines[i]); i++) code.push(lines[i]);
      i++;
      blocks.push({ type: "code", text: code.join("\n") });
    } else if (HEADING.test(line)) {
      const [, marks, text] = line.match(HEADING);
      blocks.push({ type: "heading", level: marks.length, text });
      i++;
    } else if (isTableStart(lines, i)) {
      const header = splitRow(line);
      const align = splitRow(lines[i + 1]).map((c) => (c.endsWith(":") ? (c.startsWith(":") ? "center" : "right") : "left"));
      const rows = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) {
        const cells = splitRow(lines[i]);
        rows.push(header.map((_, c) => cells[c] ?? ""));
      }
      blocks.push({ type: "table", header, align, rows });
    } else if (BULLET.test(line) || NUMBERED.test(line)) {
      const ordered = NUMBERED.test(line);
      const pattern = ordered ? NUMBERED : BULLET;
      const start = ordered ? Number(line.match(NUMBERED)[1]) : 1;
      const items = [];
      for (; i < lines.length && pattern.test(lines[i]); i++) items.push(lines[i].match(pattern).at(-1));
      blocks.push({ type: "list", ordered, start, items });
    } else {
      const text = [line];
      for (i++; i < lines.length && lines[i].trim() && !startsBlock(lines, i); i++) text.push(lines[i]);
      blocks.push({ type: "paragraph", text: text.join("\n") });
    }
  }
  return blocks;
}

// Inline: `code`, **bold**, *italic*, and a whole line wrapped in _underscores_ (the Copilot footer).
// Underscores inside words (job_role, satisfaction_score) are never treated as formatting.
export function parseInline(text) {
  const whole = String(text).match(/^_(.+)_$/s);
  if (whole) return [{ type: "em", text: whole[1] }];
  return String(text)
    .split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|(?<![\w*])\*[^\s*](?:[^*\n]*[^\s*])?\*(?![\w*]))/)
    .filter(Boolean)
    .map((part) => {
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) return { type: "code", text: part.slice(1, -1) };
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) return { type: "strong", text: part.slice(2, -2) };
      if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) return { type: "em", text: part.slice(1, -1) };
      return { type: "text", text: part };
    });
}
