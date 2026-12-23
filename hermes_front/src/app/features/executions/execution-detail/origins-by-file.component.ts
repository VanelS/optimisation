import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../../shared/icon.component';
import { FileOrigins } from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';

/**
 * The causes of the KO checks arranged for the one who corrects: one group per file to open, its causes under it.
 * The same lines as under the checks, without the file (the group says it) and with the checks they explain. Each
 * cause leads with its count: the list is what to fix, the file with the most entries first.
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
          <span class="truncate mono">{{ group.file ?? group.source }}</span>
        </h4>
        <hermes-anomaly-origins [origins]="group.origins" [moreHref]="moreHref()" [showFile]="false" [prominent]="true" />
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
    /* The file to open heads its causes: a name the user looks for, so written as data. */
    .file-head {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      padding: var(--space-4) var(--space-4) 0;
      color: var(--ink);
      font-size: var(--text-base);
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
