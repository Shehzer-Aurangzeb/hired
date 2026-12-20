/**
 * MD to HTML for [innerHTML]: headings, bullet and numbered lists, code
 * fences, paragraphs, **bold**, `code` and http(s) links. The text is escaped
 * first and Angular sanitizes [innerHTML] again.
 * ponytail: covers what notes use; a library (marked) when tables or nesting matter.
 */
export function markdown(text: string): string {
  const html: string[] = [];
  let list: 'ul' | 'ol' | null = null;
  let para: string[] = [];
  let code: string[] | null = null;
  const flush = () => {
    if (para.length) html.push(`<p>${inline(para.join(' '))}</p>`);
    para = [];
    if (list) html.push(`</${list}>`);
    list = null;
  };
  for (const line of text.split('\n')) {
    if (code) {
      if (line.trim().startsWith('```')) {
        html.push(`<pre><code>${code.join('\n')}</code></pre>`);
        code = null;
      } else code.push(escape(line));
      continue;
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    const item = /^\s*(?:([-*+])|\d+[.)])\s+(.*)$/.exec(line);
    if (line.trim().startsWith('```')) {
      flush();
      code = [];
    } else if (heading) {
      flush();
      html.push(`<h3>${inline(heading[2])}</h3>`);
    } else if (item) {
      const kind = item[1] ? 'ul' : 'ol';
      if (para.length || list !== kind) flush();
      if (!list) html.push(`<${(list = kind)}>`);
      html.push(`<li>${inline(item[2])}</li>`);
    } else if (!line.trim()) {
      flush();
    } else {
      if (list) flush();
      para.push(line.trim());
    }
  }
  if (code) html.push(`<pre><code>${code.join('\n')}</code></pre>`);
  flush();
  return html.join('');
}

function escape(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** Code spans stay as typed: bold and links apply only outside them (odd split parts are code). */
function inline(text: string): string {
  return escape(text)
    .split(/`([^`]+)`/)
    .map((part, i) =>
      i % 2
        ? `<code>${part}</code>`
        : part
            .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
            .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>'),
    )
    .join('');
}
