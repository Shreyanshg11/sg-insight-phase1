import { focusWhenScrollable } from "../../lib/focusWhenScrollable.js";
import { parseInline, parseMarkdown } from "../../lib/markdown.js";

const TAGS = { code: "code", strong: "strong", em: "em" };

function Inline({ text }) {
  return parseInline(text).map((part, i) => {
    const Tag = TAGS[part.type];
    return Tag ? <Tag key={i}>{part.text}</Tag> : part.text;
  });
}

function Block({ block }) {
  if (block.type === "heading") {
    const Tag = `h${Math.min(block.level + 1, 6)}`;
    return <Tag><Inline text={block.text} /></Tag>;
  }
  if (block.type === "code") return <pre><code>{block.text}</code></pre>;
  if (block.type === "list") {
    const Tag = block.ordered ? "ol" : "ul";
    return (
      <Tag start={block.ordered ? block.start : undefined}>
        {block.items.map((item, i) => <li key={i}><Inline text={item} /></li>)}
      </Tag>
    );
  }
  if (block.type === "table") {
    return (
      <section className="md-table" ref={focusWhenScrollable} aria-label="Results table">
        <table>
          <thead>
            <tr>{block.header.map((cell, i) => <th key={i} style={{ textAlign: block.align[i] }}><Inline text={cell} /></th>)}</tr>
          </thead>
          <tbody>
            {block.rows.map((row, r) => (
              <tr key={r}>{row.map((cell, i) => <td key={i} style={{ textAlign: block.align[i] }}><Inline text={cell} /></td>)}</tr>
            ))}
          </tbody>
        </table>
      </section>
    );
  }
  return <p><Inline text={block.text} /></p>;
}

export default function MarkdownMessage({ content }) {
  return (
    <div className="md-body">
      {parseMarkdown(content).map((block, i) => <Block key={i} block={block} />)}
    </div>
  );
}
