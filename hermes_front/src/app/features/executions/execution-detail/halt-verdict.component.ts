import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { StepGroup } from './fused-run';

/**
 * The verdict of a fused run stopped after its enrichment, read before anything else: where the run is, one
 * sentence saying what blocks (or that nothing does), and the enriched entries split between ready and blocked.
 * The one dark surface of the screen: it is the answer the page exists for, the cards under it are how to act on it.
 */
@Component({
  selector: 'hermes-halt-verdict',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<section class="verdict" [class.blocked]="blocked()" [class.clear]="!blocked()" [attr.aria-label]="'EXECUTIONS.VERDICT.TITLE' | translate">
    @let counts = { ko: (ko() | hNumber), rows: (rows() | hNumber) };
    @if (track().length) {
      <ol class="track">
        @for (p of track(); track p.key; let last = $last) {
          <li [attr.data-state]="p.state" [class.grow]="!last">
            <span class="node" aria-hidden="true">
              @if (p.state === 'done') {
                <hermes-icon name="check" [size]="13" [stroke]="2.6" />
              }
            </span>
            <span class="label">
              <span class="name">{{ p.labelKey ? (p.labelKey | translate) : p.label }}</span>
              @if (p.state === 'waiting') {
                <span class="sub">{{ waitingKey() | translate }}</span>
              } @else if (p.state === 'done' && p.durationS !== null) {
                <span class="sub time" [attr.title]="'EXECUTIONS.FUSED.PHASE_DURATION' | translate">{{ p.durationS | hDuration }}</span>
              }
            </span>
            @if (!last) {
              <span class="link" aria-hidden="true"></span>
            }
          </li>
        }
      </ol>
    }
    <div class="body">
      <div class="say">
        <h2 id="verdict-title">{{ title() | translate: counts }}</h2>
        <p>{{ text() | translate: counts }}</p>
      </div>
      @if (rows(); as total) {
        <div class="measure">
          <div class="total">
            <span>{{ 'EXECUTIONS.VERDICT.ENRICHED' | translate }}</span>
            <strong data-count="rows">{{ total | hNumber }}</strong>
          </div>
          <div class="bar" role="img" [attr.aria-label]="'EXECUTIONS.VERDICT.BAR' | translate: { ready: (ready() | hNumber), ko: (ko() | hNumber) }">
            <span data-segment="ready" [style.flex-grow]="ready()"></span>
            @if (ko() > 0) {
              <span data-segment="ko" [style.flex-grow]="ko()"></span>
            }
          </div>
          <div class="legend">
            <span class="ready"
              ><i aria-hidden="true"></i>{{ 'EXECUTIONS.VERDICT.READY' | translate }} <strong data-count="ready">{{ ready() | hNumber }}</strong></span
            >
            <span class="ko" [class.none]="ko() === 0"
              ><i aria-hidden="true"></i>{{ 'EXECUTIONS.VERDICT.BLOCKED' | translate }} <strong data-count="ko">{{ ko() | hNumber }}</strong></span
            >
          </div>
          @if (review() > 0) {
            <p class="review">
              {{ 'EXECUTIONS.VERDICT.REVIEW' | translate }} <strong data-count="review">{{ review() | hNumber }}</strong>
            </p>
          }
        </div>
      }
    </div>
  </section>`,
  styles: `
    :host {
      display: block;
      /* The states on the dark surface: lighter than the tokens of the light surfaces, each at 8:1 or more on it. */
      --on-dark: #fff;
      --on-dark-soft: var(--violet-100);
      --on-dark-ko: #ff9d8f;
      --on-dark-warn: var(--warn-brd);
    }
    .verdict {
      display: flex;
      flex-direction: column;
      gap: var(--space-6);
      padding: var(--space-6) var(--space-8) var(--space-8);
      border-radius: var(--radius-xl);
      background:
        radial-gradient(820px 300px at 88% -20%, rgba(168, 100, 232, 0.5), transparent 62%),
        var(--violet-900);
      box-shadow: var(--shadow-lg);
      color: var(--on-dark);
    }
    .track {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-sm);
    }
    .track li {
      display: flex;
      align-items: center;
      gap: var(--space-3);
    }
    .track li.grow {
      flex: 1 1 180px;
    }
    .node {
      flex: none;
      display: grid;
      place-items: center;
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background: var(--violet-500);
      color: var(--violet-900);
    }
    li[data-state='todo'] .node {
      background: transparent;
      box-shadow: inset 0 0 0 2px rgba(255, 255, 255, 0.4);
    }
    li[data-state='waiting'] .node {
      background: var(--gate, var(--violet-300));
      animation: gate 1.8s var(--ease-out) infinite;
    }
    .verdict.blocked {
      --gate: var(--on-dark-ko);
      --gate-link: var(--on-dark-ko);
    }
    @keyframes gate {
      from {
        box-shadow: 0 0 0 0 rgba(255, 255, 255, 0.45);
      }
      to {
        box-shadow: 0 0 0 12px rgba(255, 255, 255, 0);
      }
    }
    .label {
      display: flex;
      flex-direction: column;
      line-height: 1.3;
    }
    .name {
      font-weight: 600;
    }
    .sub {
      color: var(--on-dark-soft);
      font-size: var(--text-xs);
    }
    .time {
      font-variant-numeric: tabular-nums;
    }
    .link {
      flex: 1;
      min-width: 24px;
      height: 2px;
      border-radius: 2px;
      background: var(--violet-500);
    }
    /* The link that leads to the phase waiting for the user: not walked yet. */
    li[data-state='done']:has(+ li[data-state='waiting']) .link {
      background: repeating-linear-gradient(90deg, var(--gate-link, var(--violet-300)) 0 8px, transparent 8px 14px);
    }
    li[data-state='waiting'] .link,
    li[data-state='todo'] .link {
      background: rgba(255, 255, 255, 0.25);
    }
    .body {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-6) var(--space-10);
    }
    .say {
      flex: 1 1 420px;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    h2 {
      margin: 0;
      color: inherit;
      font: 700 clamp(28px, 1.9vw + 12px, 44px) / 1.06 var(--font-brand);
      letter-spacing: -0.025em;
      text-wrap: balance;
    }
    .say p {
      max-width: 52ch;
      margin: 0;
      color: var(--on-dark-soft);
      font-size: 15px;
      line-height: 1.5;
      text-wrap: pretty;
    }
    .measure {
      flex: 1 1 340px;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
    }
    .total {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-3);
      color: var(--on-dark-soft);
    }
    .total strong {
      color: var(--on-dark);
      font: 700 20px / 1.1 var(--font-brand);
    }
    .bar {
      display: flex;
      gap: 3px;
      height: 18px;
    }
    .bar span {
      flex: 0 1 0;
      border-radius: 3px;
    }
    .bar span:first-child {
      border-top-left-radius: 9px;
      border-bottom-left-radius: 9px;
    }
    .bar span:last-child {
      border-top-right-radius: 9px;
      border-bottom-right-radius: 9px;
    }
    [data-segment='ready'] {
      background: rgba(255, 255, 255, 0.3);
    }
    /* A few blocked entries among thousands stay visible: the segment never gets thinner than its minimum. */
    [data-segment='ko'] {
      min-width: 14px;
      background: var(--on-dark-ko);
    }
    .verdict.clear [data-segment='ready'] {
      background: var(--violet-500);
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-5);
    }
    .legend span {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
    }
    .legend i {
      width: 10px;
      height: 10px;
      border-radius: 3px;
      background: rgba(255, 255, 255, 0.45);
    }
    .verdict.clear .legend .ready i {
      background: var(--violet-500);
    }
    .legend .ko i {
      background: var(--on-dark-ko);
    }
    .legend .ko.none i {
      display: none;
    }
    .review {
      margin: 0;
      color: var(--on-dark-soft);
    }
    .review strong {
      color: var(--on-dark-warn);
    }
    @media (prefers-reduced-motion: reduce) {
      li[data-state='waiting'] .node {
        animation: none;
      }
    }
  `,
})
export class HaltVerdict {
  /** Why the run stopped: its coherence KO, or the choice of the steps alone. */
  readonly reason = input<'ko' | 'choice'>('ko');
  /** Entries the coherence checks judged KO: they block the categorization. */
  readonly ko = input(0);
  /** Entries the enrichment produced; null when the run does not say. */
  readonly rows = input<number | null>(null);
  /** Checks only to review: they block nothing. A count of checks, not of entries: one entry can be under several. */
  readonly review = input(0);
  /** Phases of the run as the page reads them (`phaseGroups`). */
  readonly phases = input<StepGroup[]>([]);

  protected readonly blocked = computed(() => this.reason() !== 'choice');
  protected readonly ready = computed(() => Math.max(0, (this.rows() ?? 0) - this.ko()));
  protected readonly waitingKey = computed(() => `EXECUTIONS.VERDICT.WAITING_${this.blocked() ? 'DECISION' : 'CHOICE'}`);

  /** The phases, the first unfinished one waiting for the user and those after it still to come. */
  protected readonly track = computed(() => {
    let waiting = false;
    return this.phases().map((phase) => {
      const done = !waiting && (phase.status === 'done' || phase.status === 'succeeded');
      const state = done ? 'done' : waiting ? 'todo' : 'waiting';
      waiting ||= !done;
      return { ...phase, state };
    });
  });

  /** One sentence for the verdict; its numbers are given by the template, written as the page writes numbers. */
  protected readonly title = computed(() => {
    const many = (count: number) => (count === 1 ? 'ONE' : 'MANY');
    if (!this.blocked()) {
      const rows = this.rows();
      return `EXECUTIONS.VERDICT.READY_${rows === null ? 'UNKNOWN' : many(rows)}`;
    }
    // No entry judged KO: a check "to review" blocks because a categorization rule reads its column.
    return this.ko() <= 0 ? 'EXECUTIONS.VERDICT.ESCALATED' : `EXECUTIONS.VERDICT.BLOCKED_${many(this.ko())}`;
  });

  protected readonly text = computed(() => {
    if (!this.blocked()) return 'EXECUTIONS.VERDICT.READY_TEXT';
    if (this.ko() <= 0) return 'EXECUTIONS.FUSED.HALT_TEXT_ESCALATED';
    return `EXECUTIONS.VERDICT.BLOCKED_TEXT_${this.ko() === 1 ? 'ONE' : 'MANY'}`;
  });
}
