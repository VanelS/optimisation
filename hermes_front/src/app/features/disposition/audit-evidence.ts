import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

/** Collapsible raw evidence. JSON is interpolated as text, never bound as HTML. */
@Component({
  selector: 'app-audit-evidence',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<details [open]="open()">
    <summary>{{ label() | translate }}</summary>
    <pre class="mono">{{ text() }}</pre>
  </details>`,
  styles: `
    details {
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--surface-alt);
    }
    summary {
      cursor: pointer;
      padding: 8px 12px;
      font-size: var(--text-xs);
      font-weight: 600;
      color: var(--label);
    }
    pre {
      margin: 0;
      padding: 10px 12px;
      max-height: 320px;
      overflow: auto;
      font-size: 11.5px;
      line-height: 1.5;
      white-space: pre-wrap;
      word-break: break-word;
      border-top: 1px solid var(--border);
    }
  `,
})
export class AuditEvidence {
  readonly evidence = input<unknown>(null);
  readonly label = input('DISPOSITION.RAW_EVIDENCE');
  readonly open = input(false);

  protected readonly text = computed(() => {
    try {
      return JSON.stringify(this.evidence(), null, 2) ?? '—';
    } catch {
      return String(this.evidence());
    }
  });
}
