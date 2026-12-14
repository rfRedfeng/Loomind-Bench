// Lightweight XSS-safe Markdown renderer (headings, GFM tables, task lists,
// nested lists, blockquotes, fenced code, inline formatting, Obsidian embeds).

function esc(s: string) {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function splitTableRow(line: string): string[] {
  const cells: string[] = [];
  let cur = '';
  for (let i = 0; i < line.length; i++) {
    if (line[i] === '\\' && line[i + 1] === '|') {
      cur += '|';
      i++;
    } else if (line[i] === '|') {
      cells.push(cur.trim());
      cur = '';
    } else {
      cur += line[i];
    }
  }
  cells.push(cur.trim());
  if (cells.length > 1 && line.trimStart().startsWith('|')) cells.shift();
  if (cells.length > 1 && line.trimEnd().endsWith('|')) cells.pop();
  return cells;
}

function isTableSep(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes('|')) return false;
  return /^\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?$/.test(trimmed);
}

function parseAlignments(sepLine: string): string[] {
  return splitTableRow(sepLine).map((cell) => {
    const left = cell.startsWith(':');
    const right = cell.endsWith(':');
    if (left && right) return 'md-align-center';
    if (right) return 'md-align-right';
    return left ? 'md-align-left' : '';
  });
}

type ListFrame = { kind: 'ul' | 'ol'; indent: number; hasLi: boolean };

export function mdToHtml(src: string): string {
  if (!src) return '';
  const lines = esc(src).split(/\r?\n/);
  const out: string[] = [];
  const lists: ListFrame[] = [];
  let inCode = false;
  let para: string[] = [];
  let bqLines: string[] = [];

  const flushPara = () => {
    if (para.length) {
      out.push(`<p>${para.join('<br>')}</p>`);
      para = [];
    }
  };

  const flushQuote = () => {
    if (bqLines.length) {
      out.push(`<blockquote><p>${bqLines.join('<br>')}</p></blockquote>`);
      bqLines = [];
    }
  };

  const closeListsTo = (targetLen = 0) => {
    while (lists.length > targetLen) {
      const top = lists.pop()!;
      if (top.hasLi) out.push('</li>');
      out.push(`</${top.kind}>`);
    }
  };

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];

    if (raw.trimEnd().startsWith('```')) {
      flushPara();
      flushQuote();
      closeListsTo(0);
      out.push(inCode ? '</code></pre>' : '<pre><code>');
      inCode = !inCode;
      continue;
    }
    if (inCode) {
      out.push(raw);
      continue;
    }

    const line = raw.trimEnd();

    if (!line.trim()) {
      flushPara();
      flushQuote();
      closeListsTo(0);
      continue;
    }

    // Blockquote lines
    const bq = /^&gt;\s?(.*)$/.exec(line);
    if (bq) {
      flushPara();
      closeListsTo(0);
      bqLines.push(inline(bq[1]));
      continue;
    }
    flushQuote();

    // Headings h1-h6
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) {
      flushPara();
      closeListsTo(0);
      const lvl = h[1].length;
      out.push(`<h${lvl}>${inline(h[2])}</h${lvl}>`);
      continue;
    }

    // Horizontal rule
    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushPara();
      closeListsTo(0);
      out.push('<hr>');
      continue;
    }

    // GFM pipe tables
    if (i + 1 < lines.length && line.includes('|') && isTableSep(lines[i + 1])) {
      flushPara();
      closeListsTo(0);
      const headers = splitTableRow(line);
      const aligns = parseAlignments(lines[i + 1].trimEnd());
      const cols = Math.max(headers.length, aligns.length);
      const colCls = (c: number) => (aligns[c] ? ` class="${aligns[c]}"` : '');

      let tbl = '<div class="md-table-wrap"><table><thead><tr>';
      for (let c = 0; c < cols; c++) {
        tbl += `<th${colCls(c)}>${inline(headers[c] || '')}</th>`;
      }
      tbl += '</tr></thead><tbody>';

      i += 2;
      while (i < lines.length) {
        const rowLine = lines[i].trimEnd();
        if (!rowLine.trim() || !rowLine.includes('|') || rowLine.startsWith('```') || /^(#{1,6})\s/.test(rowLine)) {
          i--;
          break;
        }
        const cells = splitTableRow(rowLine);
        tbl += '<tr>';
        for (let c = 0; c < cols; c++) {
          tbl += `<td${colCls(c)}>${inline(cells[c] || '')}</td>`;
        }
        tbl += '</tr>';
        i++;
      }
      if (i >= lines.length) i = lines.length - 1;
      tbl += '</tbody></table></div>';
      out.push(tbl);
      continue;
    }

    // Nested / task lists
    const li = /^(\s*)(?:([-*+])|\d+[.)])\s+(.*)$/.exec(line);
    if (li) {
      flushPara();
      const indent = li[1].length;
      const kind: 'ul' | 'ol' = li[2] ? 'ul' : 'ol';

      while (lists.length && lists[lists.length - 1].indent > indent) {
        const pop = lists.pop()!;
        if (pop.hasLi) out.push('</li>');
        out.push(`</${pop.kind}>`);
      }

      const top = lists[lists.length - 1];
      if (!top || indent > top.indent) {
        lists.push({ kind, indent, hasLi: false });
        out.push(`<${kind}>`);
      } else if (top.kind !== kind) {
        if (top.hasLi) out.push('</li>');
        out.push(`</${top.kind}>`);
        lists.pop();
        lists.push({ kind, indent, hasLi: false });
        out.push(`<${kind}>`);
      } else if (top.hasLi) {
        out.push('</li>');
        top.hasLi = false;
      }

      const active = lists[lists.length - 1];
      const task = /^\[([ xX])\]\s+(.*)$/.exec(li[3]);
      if (task) {
        const done = task[1].toLowerCase() === 'x';
        out.push(
          `<li class="md-task${done ? ' is-done' : ''}"><span class="md-check" aria-hidden="true">${done ? '☑' : '☐'}</span><span class="md-task-body">${inline(task[2])}</span>`,
        );
      } else {
        out.push(`<li>${inline(li[3])}`);
      }
      active.hasLi = true;
      continue;
    }

    closeListsTo(0);
    para.push(inline(line));
  }

  flushPara();
  flushQuote();
  closeListsTo(0);
  if (inCode) out.push('</code></pre>');
  return out.join('\n');
}

function inline(s: string): string {
  const codeSpans: string[] = [];
  const withPlaceholders = s.replace(/`([^`]+)`/g, (_, code) => {
    const idx = codeSpans.push(code) - 1;
    return `\u0000LMCODE${idx}\u0000`;
  });
  return withPlaceholders
    .replace(/!\[\[([^\]]+)\]\]/g, '<span class="md-embed-ref">附件 · $1</span>')
    .replace(/!\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)/g, '<img src="$2" alt="$1" loading="lazy">')
    .replace(/~~([^~]+)~~/g, '<del>$1</del>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>')
    .replace(
      /\[([^\]]+)\]\(((?:https?:\/\/|\/(?!\/))[^)\s]+)\)/g,
      '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>',
    )
    .replace(/\u0000LMCODE(\d+)\u0000/g, (_, idx) => `<code>${codeSpans[Number(idx)]}</code>`);
}
