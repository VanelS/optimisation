import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { pct } from '../audit-utils';
import { FdiStats } from '../models/audit.model';

@Component({
  selector: 'app-audit-volumetry',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.VOLUMETRY.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.VOLUMETRY.SUB' | translate }}</p>
        </div>
        <span class="chip" [class.chip-violet]="stats().filtered">
          {{ (stats().filtered ? 'AUDIT.VOLUMETRY.FILTERED' : 'AUDIT.VOLUMETRY.NOT_FILTERED') | translate }}
        </span>
      </header>
      <div class="metrics">
        <div class="metric">
          <div class="metric-value">{{ stats().total_rows | hNumber }}</div>
          <div class="metric-label">{{ 'AUDIT.VOLUMETRY.TOTAL' | translate }}</div>
        </div>
        <div class="metric">
          <div class="metric-value">{{ stats().fdi_rows | hNumber }}</div>
          <div class="metric-label">{{ 'AUDIT.VOLUMETRY.FDI' | translate }} · {{ share().fdi }} %</div>
        </div>
        <div class="metric">
          <div class="metric-value">{{ stats().not_fdi_rows | hNumber }}</div>
          <div class="metric-label">{{ 'AUDIT.VOLUMETRY.NOT_FDI' | translate }} · {{ share().notFdi }} %</div>
        </div>
        @if (stats().blank_rows) {
          <div class="metric">
            <div class="metric-value warn">{{ stats().blank_rows | hNumber }}</div>
            <div class="metric-label">{{ 'AUDIT.VOLUMETRY.BLANK' | translate }}</div>
          </div>
        }
      </div>
      <div class="split" role="img" [attr.aria-label]="'AUDIT.VOLUMETRY.SPLIT' | translate">
        <span class="fdi" [style.width.%]="share().fdi"></span>
        <span class="not-fdi" [style.width.%]="share().notFdi"></span>
      </div>
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .split {
      display: flex;
      height: 8px;
      margin-top: var(--space-4);
      border-radius: var(--radius-full);
      overflow: hidden;
      background: var(--neutral-bg);
    }
    .fdi {
      background: var(--grad-brand);
    }
    .not-fdi {
      background: var(--violet-300);
    }
  `,
})
export class AuditVolumetryComponent {
  readonly stats = input.required<FdiStats>();
  protected readonly share = computed(() => {
    const s = this.stats();
    return { fdi: pct(s.fdi_rows, s.total_rows), notFdi: pct(s.not_fdi_rows, s.total_rows) };
  });
}
