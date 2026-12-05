// Deliberately tiny Markdown subset: headings, bold, italic, code, links,
// lists, paragraphs. Anything fancier belongs in a real library, but pulling
// one in for custom-page bodies is not worth 30KB.

function esc(s: string) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

export function mdToHtml(src: string): string {
  if (!src) return "";
  const lines = esc(src).split(/\r?\n/);
  const out: string[] = [];
  let inList = false;
  let inCode = false;
  let para: string[] = [];

  const flushPara = () => {
    if (para.length) {
      out.push(`<p>${para.join(" ")}</p>`);
      para = [];
    }
  };
  const closeList = () => {
    if (inList) { out.push("</ul>"); inList = false; }
  };

  for (const raw of lines) {
    const line = raw.trimEnd();

    if (line.startsWith("```")) {
      flushPara(); closeList();
      out.push(inCode ? "</code></pre>" : "<pre><code>");
      inCode = !inCode;
      continue;
    }
    if (inCode) { out.push(line); continue; }

    if (!line.trim()) { flushPara(); closeList(); continue; }

    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      flushPara(); closeList();
      const lvl = h[1].length;
      out.push(`<h${lvl}>${inline(h[2])}</h${lvl}>`);
      continue;
    }

    const li = /^[-*+]\s+(.*)$/.exec(line);
    if (li) {
      flushPara();
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${inline(li[1])}</li>`);
      continue;
    }

    const bq = /^&gt;\s?(.*)$/.exec(line);
    if (bq) {
      flushPara(); closeList();
      if (out.length && out[out.length - 1] === "</blockquote>") {
        out.pop();
        out.push("  " + inline(bq[1]) + "<br>");
        out.push("</blockquote>");
      } else {
        out.push("<blockquote>");
        out.push("  " + inline(bq[1]) + "<br>");
        out.push("</blockquote>");
      }
      continue;
    }

    para.push(inline(line));
  }
  flushPara(); closeList();
  if (inCode) out.push("</code></pre>");
  return out.join("\n");
}

function inline(s: string): string {
  return s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g,
             '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>');
}
