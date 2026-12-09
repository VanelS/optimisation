import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent, IconName } from '../../shared/icon.component';
import { NodeState, timelineNodes } from '../audit-utils';
import { PipelineNode } from '../models/audit.model';

const ICON: Record<NodeState, IconName> = {
  done: 'check',
  failed: 'x',
  running: 'refresh',
  skipped: 'minus',
  waiting: 'clock',
};

@Component({
  selector: 'app-audit-timeline',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.TIMELINE.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.TIMELINE.SUB' | translate }}</p>
        </div>
      </header>
      <ol class="timeline">
        @for (n of nodes(); track n.node) {
          <li [class]="n.state">
            <span class="node" aria-hidden="true">
              <hermes-icon [name]="icon[n.state]" [size]="14" [stroke]="2.4" />
            </span>
            <span class="name">{{ 'AUDIT.NODES.' + n.node.toUpperCase() | translate }}</span>
            <span class="state">{{ 'AUDIT.NODE_STATE.' + n.state.toUpperCase() | translate }}</span>
            <span class="duration mono">{{ n.duration | hDuration }}</span>
          </li>
        }
      </ol>
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .timeline {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: var(--space-3);
    }
    li {
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
      text-align: center;
    }
    li:not(:last-child)::after {
      content: '';
      position: absolute;
      top: 15px;
      left: calc(50% + 22px);
      right: calc(-50% + 22px);
      height: 2px;
      background: var(--border-mid);
    }
    li.done:not(:last-child)::after {
      background: var(--violet-500);
    }
    .node {
      width: 32px;
      height: 32px;
      border-radius: 50%;
      display: grid;
      place-items: center;
      background: var(--neutral-bg);
      color: var(--muted);
      border: 2px solid var(--border-mid);
    }
    .done .node {
      background: var(--grad-brand);
      border-color: transparent;
      color: #fff;
    }
    .failed .node {
      background: var(--ko-bg);
      border-color: var(--ko);
      color: var(--ko);
    }
    .running .node {
      border-color: var(--violet-600);
      color: var(--violet-700);
    }
    .running hermes-icon {
      animation: spin 1.2s linear infinite;
    }
    .name {
      font-weight: 600;
      font-size: var(--text-sm);
      color: var(--ink);
    }
    .state {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .failed .state {
      color: var(--ko);
    }
    .duration {
      font-size: var(--text-xs);
      color: var(--body);
    }
    @media (max-width: 720px) {
      .timeline {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      li::after {
        display: none;
      }
    }
  `,
})
export class AuditTimelineComponent {
  readonly status = input<string | null | undefined>(null);
  readonly durations = input<Partial<Record<PipelineNode, number>> | null | undefined>(null);
  protected readonly icon = ICON;
  protected readonly nodes = computed(() => timelineNodes(this.status(), this.durations()));
}
