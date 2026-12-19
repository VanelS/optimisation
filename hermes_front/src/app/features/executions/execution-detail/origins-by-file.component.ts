import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../../shared/icon.component';
import { FileOrigins } from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';

/**
 * The causes of the KO checks arranged for the one who corrects: one group per file to open, its causes under it.
 * The same lines as under the checks, without the file (the group says it) and with the checks they explain.
 */
@Component({
  selector: 'hermes-origins-by-file',
  imports: [TranslatePipe, IconComponent, AnomalyOrigins],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<ul class="files" [attr.aria-label]="'EXECUTIONS.ORIGINS.FILES' | translate">
    @for (group of files(); track group.source) {
      <li>
        <h4 class="file-head">
          <hermes-icon name="file-sheet" [size]="16" />
          <span class="truncate">{{ group.file ?? group.source }}</span>
        </h4>
        <hermes-anomaly-origins [origins]="group.origins" [moreHref]="moreHref()" [showFile]="false" />
      </li>
    }
  </ul>`,
  styles: `
    :host {
      display: block;
    }
    .files {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .files > li {
      border-bottom: 1px solid var(--border);
    }
    .files > li:last-child {
      border-bottom: none;
    }
    /* Same rhythm as a check heading its causes, in the other view. */
    .file-head {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      padding: 9px var(--space-2);
      color: var(--ink);
      font-size: var(--text-sm);
      font-weight: 500;
    }
    .file-head .hermes-icon {
      flex: none;
      color: var(--muted);
    }
  `,
})
export class OriginsByFile {
  readonly files = input.required<FileOrigins[]>();
  /** Link to the file that lists every value, when the run has it. */
  readonly moreHref = input<string | null>(null);
}
