import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { TaxonomyMacro } from './evaluation.model';

const withCurrent = (list: string[], current: string) =>
  current && !list.includes(current) ? [current, ...list] : list;

/** Macro/submacro pickers: dropdowns when the taxonomy is known, free text with suggestions otherwise. */
@Component({
  selector: 'hermes-taxonomy-fields',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="field">
      <label [for]="idPrefix() + '-macro'">{{ 'EVALUATIONS.FIELDS.MACRO' | translate }}</label>
      @if (taxonomy(); as tax) {
        <select
          class="input"
          [id]="idPrefix() + '-macro'"
          [disabled]="disabled()"
          [class.invalid]="!!macroError()"
          (change)="setMacro($any($event.target).value)"
        >
          <option value="" [selected]="!macro()">{{ emptyLabel() | translate }}</option>
          @for (m of macros(); track m) {
            <option [value]="m" [selected]="m === macro()">{{ m }}</option>
          }
        </select>
      } @else {
        <input
          class="input"
          type="text"
          maxlength="200"
          autocomplete="off"
          [id]="idPrefix() + '-macro'"
          [attr.list]="idPrefix() + '-macro-list'"
          [value]="macro()"
          [disabled]="disabled()"
          [class.invalid]="!!macroError()"
          [placeholder]="emptyLabel() | translate"
          (input)="macro.set($any($event.target).value)"
        />
        <datalist [id]="idPrefix() + '-macro-list'">
          @for (m of macroSuggestions(); track m) {
            <option [value]="m"></option>
          }
        </datalist>
      }
      @if (macroError()) {
        <p class="field-error">{{ 'EVALUATIONS.ERRORS.' + macroError() | translate }}</p>
      }
    </div>
    <div class="field">
      <label [for]="idPrefix() + '-submacro'">{{ 'EVALUATIONS.FIELDS.SUBMACRO' | translate }}</label>
      @if (taxonomy()) {
        <select
          class="input"
          [id]="idPrefix() + '-submacro'"
          [disabled]="disabled() || !submacros().length"
          [class.invalid]="!!submacroError()"
          (change)="submacro.set($any($event.target).value)"
        >
          <option value="" [selected]="!submacro()">{{ emptyLabel() | translate }}</option>
          @for (s of submacros(); track s) {
            <option [value]="s" [selected]="s === submacro()">{{ s }}</option>
          }
        </select>
      } @else {
        <input
          class="input"
          type="text"
          maxlength="200"
          autocomplete="off"
          [id]="idPrefix() + '-submacro'"
          [attr.list]="idPrefix() + '-submacro-list'"
          [value]="submacro()"
          [disabled]="disabled()"
          [class.invalid]="!!submacroError()"
          [placeholder]="emptyLabel() | translate"
          (input)="submacro.set($any($event.target).value)"
        />
        <datalist [id]="idPrefix() + '-submacro-list'">
          @for (s of submacroSuggestions(); track s) {
            <option [value]="s"></option>
          }
        </datalist>
      }
      @if (submacroError()) {
        <p class="field-error">{{ 'EVALUATIONS.ERRORS.' + submacroError() | translate }}</p>
      }
    </div>
  `,
  styles: `
    :host {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-3) var(--space-4);
    }
    .field-error {
      margin: 0;
    }
    @media (max-width: 560px) {
      :host {
        grid-template-columns: 1fr;
      }
    }
  `,
})
export class TaxonomyFields {
  /** null while unavailable: the fields fall back to free text. */
  readonly taxonomy = input<TaxonomyMacro[] | null>(null);
  readonly macro = model('');
  readonly submacro = model('');
  readonly disabled = input(false);
  readonly idPrefix = input('taxonomy');
  readonly emptyLabel = input('EVALUATIONS.FIELDS.NONE');
  readonly macroError = input<string | null | undefined>(null);
  readonly submacroError = input<string | null | undefined>(null);
  readonly macroSuggestions = input<string[]>([]);
  readonly submacroSuggestions = input<string[]>([]);

  /** A legacy value missing from the taxonomy stays selectable instead of being silently dropped. */
  protected readonly macros = computed(() =>
    withCurrent((this.taxonomy() ?? []).map((t) => t.macro), this.macro()),
  );
  protected readonly submacros = computed(() => {
    const entry = this.taxonomy()?.find((t) => t.macro === this.macro());
    return withCurrent(entry?.submacros ?? [], this.submacro());
  });

  protected setMacro(value: string): void {
    this.macro.set(value);
    const entry = this.taxonomy()?.find((t) => t.macro === value);
    if (!entry?.submacros.includes(this.submacro())) this.submacro.set(entry?.submacros.length === 1 ? entry.submacros[0] : '');
  }
}
