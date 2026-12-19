import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent, IconName } from '../icon.component';

export const PIPELINE_NODES = ['data_ingestion', 'data_transformation', 'process_control', 'action'] as const;
export type PipelineNode = (typeof PIPELINE_NODES)[number];
export type NodeState = 'done' | 'current' | 'failed' | 'pending';

/** State of each pipeline node for a run status and its current node. */
export function nodeStates(status: string, currentNode: string | null | undefined): NodeState[] {
  const s = (status || '').toLowerCase();
  if (s === 'succeeded') return PIPELINE_NODES.map(() => 'done');
  const idx = PIPELINE_NODES.indexOf(currentNode as PipelineNode);
  if (s === 'failed') {
    // Unknown failing node: the run never got past ingestion.
    const at = idx < 0 ? 0 : idx;
    return PIPELINE_NODES.map((_, i) => (i < at ? 'done' : i === at ? 'failed' : 'pending'));
  }
  if (idx < 0) return PIPELINE_NODES.map(() => 'pending');
  return PIPELINE_NODES.map((_, i) => (i < idx ? 'done' : i === idx ? 'current' : 'pending'));
}

/** A node drawn in place of the four pipeline nodes: its label is a translation key, else plain text. */
export interface TimelineItem {
  key: string;
  state: NodeState;
  labelKey?: string | null;
  label?: string | null;
}

const ICON: Record<NodeState, IconName> = {
  done: 'check',
  current: 'refresh',
  failed: 'x',
  pending: 'clock',
};

/** Linear pipeline progress: ingestion → transformation → control → action, or the `items` it is given. */
@Component({
  selector: 'hermes-node-timeline',
  imports: [IconComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<ol class="timeline" [style.--nodes]="nodes().length" [attr.aria-label]="'EXECUTIONS.NODES.ARIA' | translate">
    @for (node of nodes(); track node.key; let last = $last) {
      <li class="node" [class]="node.state" [attr.aria-current]="node.state === 'current' ? 'step' : null">
        <span class="bullet" aria-hidden="true">
          <hermes-icon [name]="node.icon" [size]="14" [stroke]="2.4" [class.spin]="node.state === 'current'" />
        </span>
        <span class="text">
          <span class="label">{{ node.labelKey ? (node.labelKey | translate) : node.label }}</span>
          @if (node.descKey) {
            <span class="desc">{{ node.descKey | translate }}</span>
          }
          <span class="sr-only">{{ 'EXECUTIONS.NODES.STATE_' + node.state.toUpperCase() | translate }}</span>
        </span>
        @if (!last) {
          <span class="bar" aria-hidden="true"></span>
        }
      </li>
    }
  </ol>`,
  styles: `
    .timeline {
      display: grid;
      grid-template-columns: repeat(var(--nodes, 4), minmax(0, 1fr));
      gap: 0;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .node {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding-right: 16px;
    }
    .bullet {
      position: relative;
      z-index: 1;
      width: 28px;
      height: 28px;
      border-radius: 50%;
      display: grid;
      place-items: center;
      background: var(--neutral-bg);
      color: var(--muted);
      border: 1px solid var(--border);
    }
    .bar {
      position: absolute;
      top: 14px;
      left: 32px;
      right: 4px;
      height: 2px;
      border-radius: 2px;
      background: var(--border);
    }
    .text {
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .label {
      font-weight: 600;
      font-size: var(--text-sm);
      color: var(--ink);
    }
    .desc {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .done .bullet {
      background: var(--ok-bg);
      border-color: var(--ok-brd);
      color: var(--ok);
    }
    .done .bar {
      background: var(--ok-brd);
    }
    .current .bullet {
      background: var(--violet-50);
      border-color: var(--violet-300);
      color: var(--violet-700);
      box-shadow: 0 0 0 4px var(--violet-50);
    }
    .failed .bullet {
      background: var(--ko-bg);
      border-color: var(--ko-brd);
      color: var(--ko);
    }
    .pending .label {
      color: var(--muted);
    }
    .spin {
      animation: spin 1.2s linear infinite;
    }
    @media (max-width: 720px) {
      .timeline {
        grid-template-columns: 1fr 1fr;
        row-gap: 16px;
      }
      .bar {
        display: none;
      }
    }
  `,
})
export class NodeTimeline {
  readonly status = input.required<string>();
  readonly currentNode = input<string | null | undefined>(null);
  /** Nodes to draw instead of the four pipeline nodes (the steps of one phase of a fused run). */
  readonly items = input<TimelineItem[] | null>(null);

  protected readonly nodes = computed(() => {
    const items = this.items();
    if (items) {
      return items.map((item) => ({
        key: item.key,
        state: item.state,
        icon: ICON[item.state],
        labelKey: item.labelKey ?? null,
        label: item.label ?? item.key,
        descKey: null as string | null,
      }));
    }
    return nodeStates(this.status(), this.currentNode()).map((state, i) => ({
      key: PIPELINE_NODES[i] as string,
      state,
      icon: ICON[state],
      labelKey: `EXECUTIONS.NODES.${PIPELINE_NODES[i].toUpperCase()}.LABEL` as string | null,
      label: PIPELINE_NODES[i] as string,
      descKey: `EXECUTIONS.NODES.${PIPELINE_NODES[i].toUpperCase()}.DESC` as string | null,
    }));
  });
}
