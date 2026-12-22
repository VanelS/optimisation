import { HttpErrorResponse } from '@angular/common/http';
import { Component, input, output, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { Observable, of, throwError } from 'rxjs';
import { Api } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ToastService } from '../../../../core/toast.service';
import { ControlDetailStore } from '../control-detail.store';
import { MappingImport } from '../rules-import/mapping-import';
import { RulesImportApi } from '../rules-import/rules-import-api';
import { RulesTab } from './rules-tab';
import { SettingsPane } from './settings-pane';
import { stubNativeDialog } from '../../../../shared/categorization-rules-panel/native-dialog.testing';

stubNativeDialog();

const CONTROL = 'manual_entries_categorization';
const rule = (id: number, enabled = true): CategorizationRule => ({
  rule_id: id,
  enabled,
  macro_category: 'Fees',
  submacro_category: 'Brokerage',
  conditions: [{ column: 'PCI', op: 'eq', value: String(600000 + id) }],
});

@Component({ selector: 'hermes-mapping-import', template: '' })
class MappingImportStub {
  readonly controlId = input<string>();
  readonly champion = input<string | null>();
  readonly canPromote = input(true);
  readonly imported = output<unknown>();
  readonly restored = output<unknown>();
}
@Component({ selector: 'hermes-control-settings-pane', template: '' })
class SettingsPaneStub {}

type Save = [rules: CategorizationRule[], baseVersion: string | null, makeChampion: boolean];

describe('RulesTab — the draft of the rules', () => {
  let fixture: ComponentFixture<RulesTab>;
  let el: HTMLElement;
  let stored: CategorizationRule[];
  let saves: Save[];
  let previews: unknown[];
  let toasts: string[];
  /** What the back end answers to the next save: a version, or a refusal. */
  let answer: (save: Save) => Observable<{ control_id: string; version: string; is_champion: boolean }>;

  const champion = signal<string | null>('v004');
  const canPromote = signal(true);
  const store = {
    controlId: signal(CONTROL),
    champion,
    canPromote,
    versions: signal(['v004']),
    isCategorization: signal(true),
    isSectionSetting: signal(false),
    rules: signal([]),
    rulesSummary: signal(null),
    rulesSummaryState: signal('none'),
    lastRun: signal(null),
    lastRunId: signal(null),
    definitionState: signal('ready'),
    ensureRulesSummary: () => undefined,
    loadDefinition: () => undefined,
    refreshControl: () => undefined,
  };

  const rows = () => [...el.querySelectorAll('tbody tr td.num.mono')].map((td) => Number(td.textContent?.trim().split(/\s+/).at(-1)));
  const button = (selector: string) => el.querySelector<HTMLButtonElement>(selector)!;
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    await fixture.whenStable();
  };
  const click = async (selector: string) => {
    button(selector).click();
    await settle();
  };
  const confirm = () => click('hermes-confirm-dialog .modal-foot button:last-child');
  const selectAll = async () => {
    const box = el.querySelector<HTMLInputElement>('input.select-all')!;
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await settle();
  };

  async function open() {
    saves = [];
    previews = [];
    toasts = [];
    TestBed.configureTestingModule({
      providers: [
        provideTranslateService(),
        provideRouter([]),
        { provide: ControlDetailStore, useValue: store },
        { provide: ToastService, useValue: { success: (key: string) => toasts.push(key), error: (key: string) => toasts.push(key) } },
        {
          provide: RulesImportApi,
          useValue: {
            saveRules: (_: string, rules: CategorizationRule[], base: string | null, promote: boolean) => {
              saves.push([rules, base, promote]);
              return answer([rules, base, promote]);
            },
          },
        },
        {
          provide: Api,
          useValue: {
            getCategorizationRules: () => of(stored),
            listExecutions: () => of([{ run_id: 'run-7', control_date: '2026-11-30', control_version: 'v004' }]),
            validateCategorizationRules: () => of({ od_columns: ['PCI'], sample_rows: [] }),
            getCategorizationRuleActivity: (_: string, body: unknown) => {
              previews.push(body);
              return throwError(() => new HttpErrorResponse({ status: 404 }));
            },
          },
        },
      ],
    });
    TestBed.overrideComponent(RulesTab, {
      remove: { imports: [MappingImport, SettingsPane] },
      add: { imports: [MappingImportStub, SettingsPaneStub] },
    });
    fixture = TestBed.createComponent(RulesTab);
    el = fixture.nativeElement as HTMLElement;
    await settle();
  }

  beforeEach(() => {
    localStorage.clear();
    champion.set('v004');
    canPromote.set(true);
    stored = Array.from({ length: 32 }, (_, i) => rule(i + 1));
    answer = () => of({ control_id: CONTROL, version: 'v005', is_champion: true });
  });

  it('disabling thirty-two rules, deleting one and saving is ONE call and one version, promoted', async () => {
    await open();
    expect(el.querySelector('.draft-bar')).toBeNull();
    await selectAll();
    await click('button.batch-disable');
    await click('button.delete-rule');
    expect(saves).toEqual([]);
    expect(el.querySelector('.draft-bar')?.textContent).toContain('CONTROLS.RULES_DRAFT.TITLE');
    expect(rows()).toHaveLength(31);

    await click('button.save-draft');
    await confirm();
    expect(saves).toHaveLength(1);
    const [rules, base, promote] = saves[0];
    expect(rules.map((r) => r.rule_id)).toEqual(Array.from({ length: 31 }, (_, i) => i + 2));
    expect(rules.every((r) => r.enabled === false)).toBe(true);
    expect([base, promote]).toEqual(['v004', true]);
    expect(toasts).toEqual(['CONTROLS.RULES.VERSION_CHAMPION']);
    expect(el.querySelector('.draft-bar')).toBeNull();
    expect(localStorage.getItem(`hermes.rules-draft.${CONTROL}`)).toBeNull();
  });

  it('sends an untouched rule back exactly as the server sent it', async () => {
    await open();
    await click('button.delete-rule');
    await click('button.save-draft');
    await confirm();
    expect(saves[0][0][0]).toBe(stored[1]);
  });

  it('a role that may not promote saves a version that waits, and is told so', async () => {
    canPromote.set(false);
    answer = () => of({ control_id: CONTROL, version: 'v005', is_champion: false });
    await open();
    await click('button.delete-rule');
    expect(button('button.save-draft').textContent).toContain('CONTROLS.RULES_DRAFT.SAVE');
    expect(button('button.save-draft').textContent).not.toContain('SAVE_PROMOTE');
    await click('button.save-draft');
    await confirm();
    expect(saves[0].slice(1)).toEqual(['v004', false]);
    expect(toasts).toEqual(['CONTROLS.RULES.VERSION_WAITING']);
  });

  it('asks before saving on a champion that moved, then saves on the champion of the moment', async () => {
    const refusal = new HttpErrorResponse({ status: 409, error: { detail: { message: 'moved', champion: 'v009' } } });
    answer = ([, base]) => (base === null ? of({ control_id: CONTROL, version: 'v010', is_champion: true }) : throwError(() => refusal));
    await open();
    await click('button.delete-rule');
    await click('button.save-draft');
    await confirm();
    expect(el.querySelector('hermes-confirm-dialog h2')?.textContent).toContain('CONTROLS.RULES_DRAFT.CONFLICT_TITLE');
    expect(el.querySelector('.draft-bar')).not.toBeNull();
    await confirm();
    expect(saves.map(([, base]) => base)).toEqual(['v004', null]);
    expect(el.querySelector('.draft-bar')).toBeNull();
  });

  it('keeps the draft when the save fails, and says why', async () => {
    answer = () => throwError(() => new HttpErrorResponse({ status: 422, error: { detail: 'Règle 9 : aucune formule ne peut l’écrire.' } }));
    await open();
    await click('button.delete-rule');
    await click('button.save-draft');
    await confirm();
    expect(toasts).toEqual(['Règle 9 : aucune formule ne peut l’écrire.']);
    expect(el.querySelector('.draft-bar')).not.toBeNull();
    expect(rows()).toHaveLength(31);
  });

  it('discards the draft and restores deleted rules', async () => {
    await open();
    await click('button.delete-rule');
    expect(rows()).toHaveLength(31);
    await click('button.restore-removed');
    expect(rows()).toHaveLength(32);
    expect(el.querySelector('.draft-bar')).toBeNull();

    await selectAll();
    await click('button.batch-disable');
    await click('button.discard-draft');
    await confirm();
    expect(el.querySelector('.draft-bar')).toBeNull();
    expect(el.querySelectorAll('tbody tr.disabled')).toHaveLength(0);
    expect(saves).toEqual([]);
  });

  it('finds the draft again after the page was closed, and says when the champion moved meanwhile', async () => {
    await open();
    await click('button.delete-rule');
    TestBed.resetTestingModule();

    champion.set('v006');
    await open();
    expect(rows()).toHaveLength(31);
    expect(el.querySelector('.draft-bar.outdated')?.textContent).toContain('CONTROLS.RULES_DRAFT.OUTDATED');
    await click('button.save-draft');
    await confirm();
    // The base version sent is the one the draft began on: the server decides.
    expect(saves[0][1]).toBe('v004');
  });

  it('counts the hits of the draft, on the run chosen', async () => {
    await open();
    await click('button.update-hits');
    expect(previews).toEqual([{}]);
    await click('button.delete-rule');
    const select = el.querySelector<HTMLSelectElement>('select.run-select')!;
    expect([...select.options].map((o) => o.value)).toEqual(['', 'run-7']);
    select.value = 'run-7';
    select.dispatchEvent(new Event('change'));
    await settle();
    await click('button.update-hits');
    const last = previews.at(-1) as { run_id: string; rules: CategorizationRule[] };
    expect(last.run_id).toBe('run-7');
    expect(last.rules).toHaveLength(31);
  });
});
