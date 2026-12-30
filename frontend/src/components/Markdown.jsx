// Release notes from GitHub are Markdown. This draws the small part of it
// that change notes use (headings, lists, paragraphs, **bold**, `code`,
// [links](https://…)) as React elements, so nothing in the notes is ever
// treated as HTML. Anything else shows as plain text.

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/g;

function inline(text, keyBase) {
  const parts = text.split(INLINE).filter((p) => p !== '');
  return parts.map((p, i) => {
    const key = `${keyBase}-${i}`;
    if (p.startsWith('**') && p.endsWith('**') && p.length > 4) return <strong key={key}>{p.slice(2, -2)}</strong>;
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2) {
      return <code key={key} className="rounded-sm bg-zinc-100 px-1 font-mono text-[0.9em] dark:bg-zinc-800">{p.slice(1, -1)}</code>;
    }
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(p);
    if (link) {
      // Only web links; anything else (javascript:, data:) stays text.
      if (/^https?:\/\//i.test(link[2])) {
        return <a key={key} href={link[2]} target="_blank" rel="noreferrer" className="text-teal-700 underline dark:text-teal-300">{link[1]}</a>;
      }
      return <span key={key}>{link[1]}</span>;
    }
    return <span key={key}>{p}</span>;
  });
}

export default function Markdown({ text }) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let list = null;
  let para = [];

  function flushPara() {
    if (para.length) blocks.push({ kind: 'p', text: para.join(' ') });
    para = [];
  }
  function flushList() {
    if (list) blocks.push(list);
    list = null;
  }

  for (const raw of lines) {
    const line = raw.trimEnd();
    const heading = /^(#{1,6})\s+(.*)$/.exec(line.trim());
    const item = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (!line.trim()) {
      flushPara();
      flushList();
    } else if (heading) {
      flushPara();
      flushList();
      blocks.push({ kind: 'h', text: heading[2] });
    } else if (item) {
      flushPara();
      if (!list) list = { kind: 'ul', items: [] };
      list.items.push(item[1]);
    } else if (list && /^\s{2,}\S/.test(raw)) {
      // A wrapped list item.
      list.items[list.items.length - 1] += ` ${line.trim()}`;
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara();
  flushList();

  return (
    <div className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
      {blocks.map((b, i) => {
        if (b.kind === 'h') return <h4 key={i} className="pt-1 font-semibold text-zinc-900 dark:text-zinc-100">{inline(b.text, i)}</h4>;
        if (b.kind === 'ul') {
          return (
            <ul key={i} className="list-disc space-y-1 pl-5">
              {b.items.map((it, j) => <li key={j}>{inline(it, `${i}-${j}`)}</li>)}
            </ul>
          );
        }
        return <p key={i}>{inline(b.text, i)}</p>;
      })}
    </div>
  );
}
