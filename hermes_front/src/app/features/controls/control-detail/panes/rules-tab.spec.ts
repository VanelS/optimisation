import { Component, input, output, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { of } from 'rxjs';
import { Api } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ToastService } from '../../../../core/toast.service';
import { AuthService } from '../../../../services/auth.service';
import { ControlDetailStore } from '../control-detail.store';
import { RuleEditorApi, RuleToSave } from '../rule-editor/rule-editor-api';
import { MappingImport } from '../rules-import/mapping-import';
import { RulesImportApi } from '../rules-import/rules-import-api';
import { RulesTab } from './rules-tab';
import { SettingsPane } from './settings-pane';

const CONTROL = 'manual_entries_categorization';
const MACRO = "if([PCI] = '601000', 'Fees', [Macro_Category])";
const rule = (id: number, enabled = true): CategorizationRule => ({
  rule_id: id,
  enabled,
  macro_category: 'Fees',
  submacro_category: 'Missing',
  conditions: [{ column: 'PCI', op: 'eq', value: String(600000 + id) }],
});

@Component({ selector: 'hermes-mapping-import', template: '' })
class MappingImportStub {
  readonly controlId = input<string>();
  readonly champion = input<string | null>();
  readonly imported = output<unknown>();
  readonly restored = output<unknown>();
}
@Component({ selector: 'hermes-control-settings-pane', template: '' })
class SettingsPaneStub {}

/**
 * The back end of the rules page, in memory: every change creates a version from the version it is given.
 * What matters here is which version each call names.
 */
class FakeRules {
  versions = new Map<string, CategorizationRule[]>([['v004', [rule(2), rule(5)]]]);
  champion = 'v004';
  calls: unknown[][] = [];

  private create(base: string | null, rules: CategorizationRule[], makeChampion: boolean) {
    const version = `v${String(this.versions.size + 4).padStart(3, '0')}`;
    this.versions.set(version, rules);
    if (makeChampion) this.champion = version;
    return of({ control_id: CONTROL, version, is_champion: makeChampion });
  }
  private at(version: string | null) {
    return this.versions.get(version ?? this.champion)!;
  }
  rules(_: string, version: string | null) {
    this.calls.push(['rules', version]);
    return of(this.at(version));
  }
  columns() {
    return of({ columns: ['PCI'], data_columns: ['PCI'], run_id: null });
  }
  check() {
    return of({ valid: true, diagnostics: [], rule: rule(1), description: 'x', macro_category: 'Fees', submacro_category: null, submacro_computed: false, columns: [] });
  }
  save(_: string, toSave: RuleToSave, base: string | null) {
    this.calls.push(['save', toSave.ruleId, base, toSave.makeChampion]);
    return this.create(base, [...this.at(base), rule(toSave.ruleId!)], toSave.makeChampion);
  }
  toggle(_: string, ids: number[], makeChampion: boolean, base: string | null) {
    this.calls.push(['toggle', ids, base, makeChampion]);
    return this.create(base, this.at(base).map((r) => ({ ...r, enabled: ids.includes(r.rule_id) })), makeChampion);
  }
  remove(_: string, ruleId: number, makeChampion: boolean, base: string | null) {
    this.calls.push(['remove', ruleId, base, makeChampion]);
    return this.create(base, this.at(base).filter((r) => r.rule_id !== ruleId), makeChampion);
  }
}

describe('RulesTab — the version being worked on', () => {
  let fixture: ComponentFixture<RulesTab>;
  let el: HTMLElement;
  let back: FakeRules;
  let promoted: string[];
  let manager: boolean;
  const champion = signal<string | null>('v004');
  const versions = signal<string[]>(['v004']);

  const store = {
    controlId: signal(CONTROL),
    champion,
    versions,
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
    // The real store reads the control again: the champion and the versions follow what the back end says.
    refreshControl: () => {
      champion.set(back.champion);
      versions.set([...back.versions.keys()]);
    },
  };

  const rows = () => [...el.querySelectorAll('tbody tr td.num.mono')].map((td) => Number(td.textContent?.trim()));
  const button = (selector: string) => el.querySelector<HTMLButtonElement>(selector)!;
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 15));
    await fixture.whenStable();
  };
  const confirm = async () => {
    button('hermes-confirm-dialog .modal-foot button:last-child').click();
    await settle();
  };
  const addRule = async () => {
    button('button.add-rule').click();
    await settle();
    const area = el.querySelector<HTMLTextAreaElement>('textarea.formula-macro')!;
    area.value = MACRO;
    area.dispatchEvent(new Event('input'));
    await new Promise((resolve) => setTimeout(resolve, 400));
    await fixture.whenStable();
    button('button.save-rule').click();
    await settle();
  };

  async function open(asManager: boolean, before?: () => void) {
    manager = asManager;
    back = new FakeRules();
    promoted = [];
    champion.set('v004');
    versions.set(['v004']);
    before?.();
    TestBed.configureTestingModule({
      providers: [
        provideTranslateService(),
        provideRouter([]),
        { provide: ControlDetailStore, useValue: store },
        { provide: RuleEditorApi, useValue: back },
        { provide: RulesImportApi, useValue: {} },
        { provide: AuthService, useValue: { hasRole: () => manager } },
        { provide: ToastService, useValue: { success: () => undefined, error: () => undefined } },
        {
          provide: Api,
          useValue: {
            setChampion: (_: string, version: string) => {
              promoted.push(version);
              back.champion = version;
              return of({ control_id: CONTROL, version, is_champion: true });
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

  it('shows the rules of the champion, with no version being worked on', async () => {
    await open(false);
    expect(rows()).toEqual([2, 5]);
    expect(el.querySelector('.working-version')).toBeNull();
    expect(back.calls).toEqual([['rules', null]]);
  });

  it('keeps a saved rule on screen: the version created becomes the one worked on', async () => {
    await open(false);
    await addRule();

    expect(back.calls.slice(1)).toEqual([
      ['save', 6, null, false],
      ['rules', 'v005'],
    ]);
    expect(rows()).toEqual([2, 5, 6]);
    expect(el.querySelector('.working-version')).not.toBeNull();
    expect(el.querySelector('hermes-rule-formula-dialog')).toBeNull();
    expect(champion()).toBe('v004');
  });

  it('starts the next change from the version being worked on, not from the champion', async () => {
    await open(false);
    await addRule();

    button('tbody tr:first-child button.chip-btn').click();
    await settle();
    // A controller is not offered the promotion, and none is sent.
    expect(el.querySelector('hermes-confirm-dialog .option')).toBeNull();
    await confirm();
    expect(back.calls.at(-2)).toEqual(['toggle', [5, 6], 'v005', false]);
    expect(back.calls.at(-1)).toEqual(['rules', 'v006']);

    button('tbody tr:last-child button[title="COMMON.DELETE"]').click();
    await settle();
    await confirm();
    expect(back.calls.at(-2)).toEqual(['remove', 6, 'v006', false]);
    expect(rows()).toEqual([2, 5]);
    expect(back.versions.get('v007')!.map((r) => [r.rule_id, r.enabled])).toEqual([
      [2, false],
      [5, true],
    ]);
  });

  it('lets a controller go back to the champion but not promote', async () => {
    await open(false);
    await addRule();
    expect(el.querySelector('button.promote-working')).toBeNull();

    button('button.leave-working').click();
    await settle();
    expect(el.querySelector('.working-version')).toBeNull();
    expect(back.calls.at(-1)).toEqual(['rules', null]);
    expect(rows()).toEqual([2, 5]);
  });

  it('lets a manager promote the version being worked on, after a confirmation', async () => {
    await open(true);
    await addRule();
    button('button.promote-working').click();
    await settle();
    expect(promoted).toEqual([]);

    await confirm();
    expect(promoted).toEqual(['v005']);
    expect(champion()).toBe('v005');
    expect(el.querySelector('.working-version')).toBeNull();
    expect(rows()).toEqual([2, 5, 6]);
  });

  it('lets work be resumed on a version saved earlier and never promoted', async () => {
    // The page is opened again later: the version saved before is still there, more recent than the champion.
    await open(false, () => {
      back.versions.set('v005', [rule(2), rule(5), rule(6)]);
      versions.set(['v004', 'v005']);
    });
    expect(rows()).toEqual([2, 5]);
    expect(el.querySelector('.working-version')).toBeNull();

    button('button.resume-version').click();
    await settle();
    expect(back.calls.at(-1)).toEqual(['rules', 'v005']);
    expect(rows()).toEqual([2, 5, 6]);
    expect(el.querySelector('.working-version')).not.toBeNull();
    expect(el.querySelector('.pending-version')).toBeNull();
  });

  it('proposes nothing to resume when the champion is the most recent version', async () => {
    await open(false, () => {
      back.versions.set('v003', [rule(2)]);
      versions.set(['v003', 'v004']);
    });
    expect(el.querySelector('.pending-version')).toBeNull();
  });

  it('offers a manager the promotion with each change, unticked', async () => {
    await open(true);
    button('tbody tr:first-child button.chip-btn').click();
    await settle();
    const option = el.querySelector<HTMLInputElement>('hermes-confirm-dialog .option input')!;
    expect(option.checked).toBe(false);
    option.click();
    await fixture.whenStable();
    await confirm();
    expect(back.calls.at(-2)).toEqual(['toggle', [5], null, true]);
    expect(el.querySelector('.working-version')).toBeNull();
    expect(champion()).toBe('v005');
  });
});
