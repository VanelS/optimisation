import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent, IconName } from './icon.component';

const MAP: Record<string, { icon: IconName; cls: string; key: string }> = {
  succeeded: { icon: 'check-circle', cls: 'ok', key: 'STATUS.SUCCEEDED' },
  done: { icon: 'check-circle', cls: 'ok', key: 'STATUS.DONE' },
  ok: { icon: 'check-circle', cls: 'ok', key: 'STATUS.OK' },
  failed: { icon: 'x', cls: 'ko', key: 'STATUS.FAILED' },
  halted: { icon: 'alert-triangle', cls: 'pending', key: 'STATUS.HALTED' },
  ko: { icon: 'x', cls: 'ko', key: 'STATUS.KO' },
  running: { icon: 'refresh', cls: 'run', key: 'STATUS.RUNNING' },
  queued: { icon: 'clock', cls: 'pending', key: 'STATUS.QUEUED' },
  pending: { icon: 'clock', cls: 'pending', key: 'STATUS.PENDING' },
  skipped: { icon: 'minus', cls: 'skip', key: 'STATUS.SKIPPED' },
};

/** Execution / rule status with icon: ✓ Succeeded, ✕ Failed, ⚠ Halted, ⟳ Running, ◷ Pending. */
@Component({
  selector: 'hermes-status-badge',
  imports: [IconComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'conf().cls' },
  template: `<hermes-icon [name]="conf().icon" [size]="13" [stroke]="2.2" [class.spin]="conf().cls === 'run'" />{{
      conf().key | translate
    }}`,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: var(--text-xs);
      font-weight: 500;
      white-space: nowrap;
    }
    :host(.ok) {
      color: var(--ok);
    }
    :host(.ko) {
      color: var(--ko);
    }
    :host(.run) {
      color: var(--violet-700);
    }
    :host(.pending) {
      color: var(--warn);
    }
    :host(.skip) {
      color: var(--muted);
    }
    .spin {
      animation: spin 1.2s linear infinite;
    }
  `,
})
export class StatusBadgeComponent {
  readonly status = input.required<string>();
  protected readonly conf = computed(
    () => MAP[this.status()?.toLowerCase()] ?? { icon: 'info' as IconName, cls: 'pending', key: this.status() },
  );
}
