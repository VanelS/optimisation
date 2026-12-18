import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../core/api';
import { runSourceUrl } from '../../features/executions/execution-detail/run-sources-api';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { scalarOptions, supportedManifest } from '../audit-utils';
import { ExecutionManifest } from '../models/audit.model';

@Component({
  selector: 'app-execution-manifest',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (m(); as m) {
      <section class="card">
        <header class="card-head">
          <div>
            <h2>{{ 'AUDIT.MANIFEST.TITLE' | translate }}</h2>
            <p class="sub">{{ 'AUDIT.MANIFEST.SUB' | translate }}</p>
          </div>
          <div class="row">
            @if (m.stage) {
              <span class="chip" [class.chip-ok]="m.stage === 'rules_compiled'" [class.chip-ko]="m.stage === 'compilation_failed'">
                {{ 'AUDIT.MANIFEST.STAGE_' + m.stage.toUpperCase() | translate }}
              </span>
            }
            <span class="chip" [class.chip-violet]="replayAvailable()">
              {{ (replayAvailable() ? 'AUDIT.MANIFEST.REPLAY_YES' : 'AUDIT.MANIFEST.REPLAY_NO') | translate }}
            </span>
          </div>
        </header>

        <div class="cols">
          <dl class="kv">
            <dt>{{ 'AUDIT.MANIFEST.RULES_SOURCE' | translate }}</dt>
            <dd>{{ m.rules_source ? ('AUDIT.MANIFEST.SOURCE_' + m.rules_source.toUpperCase() | translate) : '—' }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.CHOICE_ORIGIN' | translate }}</dt>
            <dd>{{ m.choice_origin | formatLabel }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.CONTROL_DATE' | translate }}</dt>
            <dd>{{ m.control_date | hDate }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.PARENT_RUN' | translate }}</dt>
            <dd class="mono">{{ m.parent_run_id || '—' }}</dd>
          </dl>
          <dl class="kv">
            <dt>{{ 'AUDIT.MANIFEST.ENGINE' | translate }}</dt>
            <dd class="mono">{{ m.engine_version || '—' }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.COMPILER' | translate }}</dt>
            <dd class="mono">{{ m.compiler_version || '—' }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.CONTROL_DIGEST' | translate }}</dt>
            <dd class="mono" [title]="m.control_digest || ''">{{ short(m.control_digest) }}</dd>
            <dt>{{ 'AUDIT.MANIFEST.RULES_DIGEST' | translate }}</dt>
            <dd class="mono" [title]="m.effective_rules_digest || ''">{{ short(m.effective_rules_digest) }}</dd>
          </dl>
        </div>

        <h3 class="subhead">{{ 'AUDIT.MANIFEST.INPUTS' | translate }}</h3>
        @if (inputs().length) {
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th scope="col">{{ 'AUDIT.MANIFEST.SOURCE' | translate }}</th>
                  <th scope="col">{{ 'AUDIT.MANIFEST.FILE' | translate }}</th>
                  <th scope="col">{{ 'AUDIT.MANIFEST.MODE' | translate }}</th>
                  <th scope="col" class="num">{{ 'AUDIT.MANIFEST.SIZE' | translate }}</th>
                  <th scope="col">SHA-256</th>
                </tr>
              </thead>
              <tbody>
                @for (i of inputs(); track i.key) {
                  <tr>
                    <td class="mono">{{ i.key }}</td>
                    <td>
                      @if (i.value.original_reference && runId()) {
                        <!-- The copy archived at launch, served while its fingerprint is unchanged. -->
                        <a [href]="sourceUrl(i.key)" download [title]="'AUDIT.MANIFEST.DOWNLOAD' | translate">{{ i.value.original_reference }}</a>
                      } @else {
                        {{ i.value.original_reference || '—' }}
                      }
                    </td>
                    <td>
                      {{ i.value.source_params?.mode || '—' }}
                      @if (i.value.source_params?.sheet) {
                        <span class="muted">· {{ i.value.source_params?.sheet }}</span>
                      }
                    </td>
                    <td class="num">{{ i.value.size_bytes | hBytes }}</td>
                    <td class="mono" [title]="i.value.sha256 || ''">{{ short(i.value.sha256) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        } @else {
          <p class="muted">{{ 'AUDIT.MANIFEST.NO_INPUTS' | translate }}</p>
        }

        @if (options().length) {
          <h3 class="subhead">{{ 'AUDIT.MANIFEST.OPTIONS' | translate }}</h3>
          <dl class="kv options">
            @for (o of options(); track o[0]) {
              <dt class="mono">{{ o[0] }}</dt>
              <dd>{{ o[1] | formatCell }}</dd>
            }
          </dl>
        }

        @if (m.effective_rules; as rules) {
          <h3 class="subhead row">
            {{ 'AUDIT.MANIFEST.EFFECTIVE_RULES' | translate: { count: rules.length } }}
            <button type="button" class="btn btn-ghost btn-sm" (click)="showRules.set(!showRules())" [attr.aria-expanded]="showRules()">
              <hermes-icon [name]="showRules() ? 'chevron-up' : 'chevron-down'" [size]="14" />
              {{ (showRules() ? 'AUDIT.HIDE' : 'AUDIT.SHOW') | translate }}
            </button>
          </h3>
          @if (showRules()) {
            <div class="table-wrap">
              <table class="table">
                <thead>
                  <tr>
                    <th scope="col" class="num">#</th>
                    <th scope="col">{{ 'AUDIT.MACRO' | translate }}</th>
                    <th scope="col">{{ 'AUDIT.SUBMACRO' | translate }}</th>
                    <th scope="col" class="num">{{ 'AUDIT.MANIFEST.CONDITIONS' | translate }}</th>
                    <th scope="col">{{ 'AUDIT.MANIFEST.ENABLED' | translate }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (r of rules; track $index) {
                    <tr>
                      <td class="num mono">{{ r['rule_id'] }}</td>
                      <td>{{ r['macro_category'] }}</td>
                      <td>{{ r['submacro_category'] }}</td>
                      <td class="num">{{ conditionCount(r) }}</td>
                      <td>{{ r['enabled'] !== false | formatCell }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }
        }

        @if (m.deviations?.length) {
          <h3 class="subhead">{{ 'AUDIT.MANIFEST.DEVIATIONS' | translate }}</h3>
          <ul class="list">
            @for (d of m.deviations; track $index) {
              <li>
                <span class="chip chip-warn">{{ d.kind | formatLabel }}</span>
                @if (d.source_name) {
                  <span class="mono">{{ d.source_name }}</span>
                }
                @if (d.before !== undefined) {
                  <span class="mono muted">{{ d.before | formatCell }}</span>
                  <hermes-icon name="arrow-right" [size]="12" />
                }
                @if (d.after !== undefined) {
                  <span class="mono">{{ d.after | formatCell }}</span>
                }
              </li>
            }
          </ul>
        }

        @if (m.diagnostics?.length) {
          <h3 class="subhead">{{ 'AUDIT.MANIFEST.DIAGNOSTICS' | translate }}</h3>
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th scope="col">{{ 'AUDIT.MANIFEST.KIND' | translate }}</th>
                  <th scope="col">{{ 'AUDIT.MANIFEST.SHEET' | translate }}</th>
                  <th scope="col">{{ 'AUDIT.MANIFEST.CELL' | translate }}</th>
                  <th scope="col">{{ 'AUDIT.MANIFEST.FORMULA' | translate }}</th>
                </tr>
              </thead>
              <tbody>
                @for (d of m.diagnostics; track $index) {
                  <tr>
                    <td>{{ d.kind | formatLabel }}</td>
                    <td>{{ d.sheet || '—' }}</td>
                    <td class="mono">{{ d.cell || (d.row ?? '—') }}</td>
                    <td>{{ d.formula_type || '—' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      </section>
    }
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .cols {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0 var(--space-8);
    }
    .options {
      grid-template-columns: max-content 1fr;
    }
    .list {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 6px;
      font-size: var(--text-sm);
    }
    .list li {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    @media (max-width: 900px) {
      .cols {
        grid-template-columns: 1fr;
      }
    }
  `,
})
export class ExecutionManifestComponent {
  private readonly api = inject(Api);
  readonly manifest = input<ExecutionManifest | null | undefined>(null);
  readonly replayAvailable = input(false);
  /** Run whose source files the names download; without it they stay plain text. */
  readonly runId = input<string | null>(null);

  protected readonly m = computed(() => supportedManifest(this.manifest()));
  protected readonly inputs = computed(() => Object.entries(this.m()?.inputs ?? {}).map(([key, value]) => ({ key, value })));
  protected readonly options = computed(() => scalarOptions(this.m()?.options));
  protected readonly showRules = signal(false);

  protected sourceUrl(name: string): string {
    return runSourceUrl(this.api.base, this.runId() ?? '', name);
  }

  protected short(hash: string | null | undefined): string {
    return hash ? `${hash.slice(0, 12)}…` : '—';
  }

  protected conditionCount(rule: Record<string, unknown>): number {
    return ['conditions', 'macro_conditions', 'submacro_conditions'].reduce(
      (n, k) => n + (Array.isArray(rule[k]) ? (rule[k] as unknown[]).length : 0),
      0,
    );
  }
}
