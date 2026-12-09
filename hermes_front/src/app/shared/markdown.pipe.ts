import { Pipe, PipeTransform, inject } from '@angular/core';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';

/**
 * Markdown subset → HTML for chat messages: paragraphs, headings, **bold**, *italic*, `code`,
 * fenced code blocks, lists, tables, horizontal rules and links (http(s) or same-site paths).
 *
 * Security: every fragment of the source is HTML-escaped before it is wrapped in a tag this
 * function generates itself. There is no raw-HTML passthrough of any kind, which is the only
 * reason the result may be marked trusted by the pipe.
 */
export function renderMarkdown(source: string | null | undefined): string {
  const lines = (source ?? '').replace(/\r\n?/g, '\n').split('\n');
  const out: string[] = [];
  let para: string[] = [];
  const flush = () => {
    if (para.length) out.push(`<p>${para.map(inline).join('<br>')}</p>`);
    para = [];
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = /^\s*```\s*([\w+-]*)\s*$/.exec(line);
    if (fence) {
      flush();
      const code: string[] = [];
      while (++i < lines.length && !/^\s*```\s*$/.test(lines[i])) code.push(lines[i]);
      const cls = fence[1] ? ` class="lang-${escapeHtml(fence[1])}"` : '';
      out.push(`<pre><code${cls}>${escapeHtml(code.join('\n'))}</code></pre>`);
      continue;
    }
    if (!line.trim()) {
      flush();
      continue;
    }
    const heading = /^ {0,3}(#{1,6}) (.*)$/.exec(line);
    if (heading) {
      flush();
      // Chat headings sit inside a page that already has h1/h2: shift them down.
      const level = Math.min(heading[1].length + 2, 6);
      out.push(`<h${level}>${inline(heading[2].replace(/ #+$/, '').trim())}</h${level}>`);
      continue;
    }
    if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) {
      flush();
      out.push('<hr>');
      continue;
    }
    if (isTableRow(line) && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      flush();
      const head = splitRow(line);
      const body: string[][] = [];
      i += 1;
      while (i + 1 < lines.length && isTableRow(lines[i + 1])) body.push(splitRow(lines[++i]));
      const th = head.map((c) => `<th>${inline(c)}</th>`).join('');
      const rows = body
        .map((r) => `<tr>${head.map((_, k) => `<td>${inline(r[k] ?? '')}</td>`).join('')}</tr>`)
        .join('');
      out.push(`<div class="md-table"><table><thead><tr>${th}</tr></thead><tbody>${rows}</tbody></table></div>`);
      continue;
    }
    const item = LIST_ITEM.exec(line);
    if (item) {
      flush();
      const ordered = /\d/.test(item[1]);
      const items: string[] = [];
      let m: RegExpExecArray | null = item;
      while (m && /\d/.test(m[1]) === ordered) {
        items.push(`<li>${inline(m[2])}</li>`);
        m = i + 1 < lines.length ? LIST_ITEM.exec(lines[i + 1]) : null;
        if (m && /\d/.test(m[1]) === ordered) i++;
      }
      const tag = ordered ? 'ol' : 'ul';
      out.push(`<${tag}>${items.join('')}</${tag}>`);
      continue;
    }
    para.push(line.trim());
  }
  flush();
  return out.join('');
}

const LIST_ITEM = /^\s*([-*+]|\d{1,3}[.)])\s+(.*)$/;

function isTableRow(line: string): boolean {
  const t = line.trim();
  return t.length > 1 && t.startsWith('|') && t.endsWith('|');
}
function isTableSeparator(line: string): boolean {
  return /^[\s|:-]+$/.test(line) && line.includes('|') && line.includes('-');
}
function splitRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, '|'));
}

export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** http(s) or a same-site absolute path; anything else (javascript:, data:, //host) is refused. */
export function isSafeHref(url: string): boolean {
  return /^https?:\/\/[^\s]+$/i.test(url) || /^\/(?![/\\])[^\s]*$/.test(url);
}

const INLINE_TOKEN = /`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\s]+)\)/g;

/** Inline code and links are cut out first so their content is never re-interpreted. */
function inline(text: string): string {
  let html = '';
  let last = 0;
  for (const m of text.matchAll(INLINE_TOKEN)) {
    html += emphasis(escapeHtml(text.slice(last, m.index)));
    if (m[1] !== undefined) {
      html += `<code>${escapeHtml(m[1])}</code>`;
    } else if (isSafeHref(m[3])) {
      html += `<a href="${escapeHtml(m[3])}" target="_blank" rel="noopener noreferrer">${emphasis(escapeHtml(m[2]))}</a>`;
    } else {
      html += emphasis(escapeHtml(m[2]));
    }
    last = m.index + m[0].length;
  }
  return html + emphasis(escapeHtml(text.slice(last)));
}

/** Runs on already-escaped text, so it can only add the tags below. snake_case stays intact. */
function emphasis(escaped: string): string {
  return escaped
    .replace(/\*\*(?=\S)([^*]+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^\w])__(?=\S)([^_]+?)__(?!\w)/g, '$1<strong>$2</strong>')
    .replace(/(^|[^*\w])\*(?=\S)([^*]+?)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/(^|[^\w])_(?=\S)([^_]+?)_(?!\w)/g, '$1<em>$2</em>');
}

@Pipe({ name: 'markdown' })
export class MarkdownPipe implements PipeTransform {
  private readonly sanitizer = inject(DomSanitizer);

  transform(value: string | null | undefined): SafeHtml {
    return this.sanitizer.bypassSecurityTrustHtml(renderMarkdown(value));
  }
}
