import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, output, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, switchMap } from 'rxjs';
import { Api } from '../../../../core/api';
import { ChainRequest } from '../../../../core/models';
import { IconComponent } from '../../../../shared/icon.component';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { errorDetail } from '../panes/pane-utils';
import { CHAIN_TARGET_CONTROL, chainReady, chainRequest, chainSourceNames } from './od-chain';

type ChainSlotState = 'uploading' | 'validating' | 'ok' | 'invalid' | 'error';

interface ChainSlot {
  label: string;
  filename: string | null;
  state: ChainSlotState;
  /** i18n key or server message. */
  messages: string[];
}

/** What the OD launch sends (`chain`), and whether its required files are all valid. */
export interface ChainState {
  request: ChainRequest;
  ready: boolean;
}

/** OD launch: start the categorization of manual entries once the OD succeeds, with the OD's own synthesis. */
@Component({
  selector: 'hermes-chain-panel',
  imports: [TranslatePipe, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="chain" [class.on]="enabled()">
      <label class="toggle">
        <input type="checkbox" [checked]="enabled()" [disabled]="!categorization()" (change)="toggle($any($event.target).checked)" />
        <span>{{ 'CONTROLS.LAUNCH.CHAIN.TOGGLE' | translate }}</span>
      </label>
      @if (categorizationRes.error()) {
        <p class="muted small">{{ 'CONTROLS.LAUNCH.CHAIN.UNAVAILABLE' | translate }}</p>
      }
      @if (enabled() && categorization(); as c) {
        <p class="muted small">{{ 'CONTROLS.LAUNCH.CHAIN.VERSION' | translate: { version: c.champion ?? '—' } }}</p>
        <p class="muted small">{{ 'CONTROLS.LAUNCH.CHAIN.HINT' | translate }}</p>
        @for (src of sources(); track src.name) {
          @let slot = slots()[src.name];
          <div class="chain-source">
            <span class="mono small">{{ src.name }}</span>
            @if (!src.required) {
              <span class="chip">{{ 'CONTROLS.LAUNCH.CHAIN.OPTIONAL' | translate }}</span>
            }
            @if (slot) {
              <span class="mono small truncate">{{ slot.label }}</span>
              @switch (slot.state) {
                @case ('ok') {
                  <span class="chip chip-ok"><hermes-icon name="check" [size]="11" /> {{ 'CONTROLS.LAUNCH.CHAIN.VALID' | translate }}</span>
                }
                @case ('uploading') {
                  <app-spinner />
                }
                @case ('validating') {
                  <app-spinner />
                }
                @default {
                  <span class="chip chip-ko">{{ 'CONTROLS.LAUNCH.CHAIN.INVALID' | translate }}</span>
                }
              }
              <button type="button" class="btn btn-sm btn-ghost" (click)="clear(src.name)">{{ 'COMMON.CLEAR' | translate }}</button>
            }
            <label class="btn btn-sm">
              <hermes-icon name="upload" [size]="14" />
              {{ (slot ? 'CONTROLS.LAUNCH.REPLACE' : 'CONTROLS.LAUNCH.DROP') | translate }}
              <input class="sr-only" type="file" accept=".xlsx,.xlsm,.xlsb,.csv,.dset" (change)="pick(src.name, $event)" />
            </label>
          </div>
          @for (m of slot?.messages ?? []; track $index) {
            <p class="field-error">{{ m | translate }}</p>
          }
        }
      }
    </section>
  `,
  styles: `
    .chain {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3);
      border: 1px solid var(--border, var(--violet-100));
      border-radius: var(--radius);
    }
    .chain.on {
      border-color: var(--violet-300, var(--violet-700));
    }
    .toggle {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      font-weight: 600;
    }
    .chain-source {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      flex-wrap: wrap;
    }
    .truncate {
      max-width: 220px;
    }
  `,
})
export class ChainPanel {
  /** `null` when the box is unchecked. */
  readonly changed = output<ChainState | null>();

  private readonly api = inject(Api);
  private readonly subs = new Map<string, Subscription>();

  protected readonly categorizationRes = rxResource({ stream: () => this.api.getControl(CHAIN_TARGET_CONTROL) });
  protected readonly categorization = computed(() => (this.categorizationRes.hasValue() ? this.categorizationRes.value() : null));
  protected readonly sources = computed(() => {
    const c = this.categorization();
    return c ? chainSourceNames(c) : [];
  });
  protected readonly enabled = signal(false);
  protected readonly slots = signal<Record<string, ChainSlot>>({});

  private readonly state = computed<ChainState | null>(() => {
    const c = this.categorization();
    if (!this.enabled() || !c) return null;
    const slots = Object.entries(this.slots());
    const files = Object.fromEntries(slots.filter(([, s]) => s.state === 'ok' && s.filename).map(([name, s]) => [name, s.filename!]));
    const pending = slots.some(([, s]) => s.state !== 'ok');
    return { request: chainRequest(c, files), ready: !pending && chainReady(c, files) };
  });

  constructor() {
    effect(() => this.changed.emit(this.state()));
    inject(DestroyRef).onDestroy(() => this.subs.forEach((s) => s.unsubscribe()));
  }

  protected toggle(on: boolean): void {
    this.enabled.set(on);
  }

  protected pick(name: string, event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    const version = this.categorization()?.champion ?? undefined;
    this.patch(name, { label: file.name, filename: null, state: 'uploading', messages: [] });
    this.subs.get(name)?.unsubscribe();
    this.subs.set(
      name,
      this.api
        .uploadInputChunked(file, null, CHAIN_TARGET_CONTROL)
        .pipe(
          switchMap((res) => {
            this.patch(name, { filename: res.name, state: 'validating' });
            return this.api.validateSource(CHAIN_TARGET_CONTROL, { source_name: name, filename: res.name, version, rules_source: 'inline' });
          }),
        )
        .subscribe({
          next: (v) => this.patch(name, { state: v.ok ? 'ok' : 'invalid', messages: v.errors }),
          error: (e: HttpErrorResponse) =>
            this.patch(name, { state: 'error', messages: [errorDetail(e) ?? 'CONTROLS.LAUNCH.UPLOAD_ERROR'] }),
        }),
    );
  }

  protected clear(name: string): void {
    this.subs.get(name)?.unsubscribe();
    const { [name]: _removed, ...rest } = this.slots();
    this.slots.set(rest);
  }

  private patch(name: string, change: Partial<ChainSlot>): void {
    const current = this.slots()[name] ?? { label: '', filename: null, state: 'error' as const, messages: [] };
    this.slots.set({ ...this.slots(), [name]: { ...current, ...change } });
  }
}
