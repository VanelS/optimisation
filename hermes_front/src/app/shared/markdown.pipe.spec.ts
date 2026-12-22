import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MarkdownPipe, isSafeHref, renderMarkdown } from './markdown.pipe';

/** No element or attribute may come from the source: only the tags the renderer generates. */
function generatedTagsOnly(html: string): boolean {
  const allowed = /^(p|br|h[3-6]|strong|em|code|pre|ul|ol|li|hr|div|table|thead|tbody|tr|th|td|a)$/;
  return [...html.matchAll(/<\/?([a-z0-9]+)/gi)].every((m) => allowed.test(m[1]));
}

describe('renderMarkdown', () => {
  it('escapes the old <pre> passthrough (stored XSS regression)', () => {
    const html = renderMarkdown('<pre><img src=x onerror=alert(1)>');
    expect(html).toBe('<p>&lt;pre&gt;&lt;img src=x onerror=alert(1)&gt;</p>');
    expect(html).not.toContain('<img');
    expect(generatedTagsOnly(html)).toBe(true);
  });

  it('escapes script tags and attributes everywhere', () => {
    const src = [
      '<script>alert(1)</script>',
      '# <b onclick="x()">Title</b>',
      '- <iframe src="//evil">',
      '| a | <img src=x> |',
      '|---|---|',
      '| <svg onload=1> | `<script>` |',
      '```html',
      '<script>alert(2)</script>',
      '```',
    ].join('\n');
    const html = renderMarkdown(src);
    expect(html).not.toMatch(/<(script|img|iframe|svg|b)\b/i);
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;');
    expect(html).toContain('<pre><code class="lang-html">&lt;script&gt;alert(2)&lt;/script&gt;</code></pre>');
    expect(generatedTagsOnly(html)).toBe(true);
  });

  it('refuses javascript:, data: and protocol-relative links', () => {
    for (const url of ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,x', '//evil.com', '/\\evil.com']) {
      const html = renderMarkdown(`[click](${url})`);
      expect(html).not.toContain('href');
      expect(html).toContain('click');
    }
    expect(isSafeHref('vbscript:x')).toBe(false);
  });

  it('cannot break out of the href attribute', () => {
    const html = renderMarkdown('[x](https://a.com"onmouseover="alert(1))');
    expect(html).not.toContain('"onmouseover');
    expect(html).toContain('&quot;onmouseover=&quot;');
  });

  it('renders safe links with noopener noreferrer', () => {
    expect(renderMarkdown('See [run](https://hermes.local/x) or [it](/executions/01M7)')).toBe(
      '<p>See <a href="https://hermes.local/x" target="_blank" rel="noopener noreferrer">run</a> or ' +
        '<a href="/executions/01M7" target="_blank" rel="noopener noreferrer">it</a></p>',
    );
  });

  it('renders tables with escaped cells', () => {
    const html = renderMarkdown('| Rule | KO |\n|:---|---:|\n| `books_incoherent` | 12 |\n| a \\| b | **3** |');
    expect(html).toBe(
      '<div class="md-table"><table><thead><tr><th>Rule</th><th>KO</th></tr></thead><tbody>' +
        '<tr><td><code>books_incoherent</code></td><td>12</td></tr>' +
        '<tr><td>a | b</td><td><strong>3</strong></td></tr></tbody></table></div>',
    );
  });

  it('renders headings, emphasis, inline code, lists and paragraphs', () => {
    const html = renderMarkdown(
      '## Summary\n**3 935** KO on *unit_mgr_missing* and _rpg_\n\n1. first\n2. second\n- a\n- b\n\nline 1\nline 2',
    );
    expect(html).toBe(
      '<h4>Summary</h4>' +
        '<p><strong>3 935</strong> KO on <em>unit_mgr_missing</em> and <em>rpg</em></p>' +
        '<ol><li>first</li><li>second</li></ol><ul><li>a</li><li>b</li></ul>' +
        '<p>line 1<br>line 2</p>',
    );
  });

  it('keeps snake_case identifiers and code spans literal', () => {
    expect(renderMarkdown('unit_mgr_not_fdi and `**raw**`')).toBe(
      '<p>unit_mgr_not_fdi and <code>**raw**</code></p>',
    );
  });

  it('handles empty input and unterminated fences', () => {
    expect(renderMarkdown(null)).toBe('');
    expect(renderMarkdown('```\n<x>')).toBe('<pre><code>&lt;x&gt;</code></pre>');
  });
});

describe('MarkdownPipe', () => {
  const SAMPLE = [
    '# Title',
    '',
    'A **bold** and *italic* line with `code`, a [link](https://hermes.local/x) and a [page](/executions/01M7).',
    'Second line of the paragraph.',
    '',
    '- one',
    '- two',
    '',
    '1. first',
    '2. second',
    '',
    '| Rule | KO |',
    '| --- | --- |',
    '| R1 | 3 |',
    '',
    '---',
    '',
    '```sql',
    'SELECT 1 < 2;',
    '```',
    '<script>alert(1)</script>',
  ].join('\n');

  it('returns plain HTML text: nothing is marked as trusted, Angular sanitizes it at the binding', () => {
    const html = new MarkdownPipe().transform('<b>x</b>');

    expect(html).toBe('<p>&lt;b&gt;x&lt;/b&gt;</p>');
  });

  it('is rendered by an [innerHTML] binding without losing anything the renderer generates', async () => {
    @Component({
      imports: [MarkdownPipe],
      template: `<div class="md" [innerHTML]="text | markdown"></div>`,
    })
    class Host {
      text = SAMPLE;
    }
    const warnings = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();

    const rendered = (fixture.nativeElement as HTMLElement).querySelector('.md')!;
    const reference = document.createElement('div');
    reference.innerHTML = renderMarkdown(SAMPLE);

    expect(rendered.innerHTML).toBe(reference.innerHTML);
    expect(rendered.querySelectorAll('a[target="_blank"][rel="noopener noreferrer"]').length).toBe(2);
    expect(rendered.querySelector('code.lang-sql')?.textContent).toBe('SELECT 1 < 2;');
    expect(rendered.querySelector('script')).toBeNull();
    // Angular warns when its sanitizer removes something: it must have nothing to remove here.
    expect(warnings).not.toHaveBeenCalled();
    warnings.mockRestore();
  });
});
