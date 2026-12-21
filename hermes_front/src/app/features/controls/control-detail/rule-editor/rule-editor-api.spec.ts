import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { RuleEditorApi } from './rule-editor-api';

const CONTROL = 'manual_entries_categorization';
const MACRO = "if([PCI] = '601000', 'Fees', [Macro_Category])";

describe('RuleEditorApi', () => {
  let api: RuleEditorApi;
  let http: HttpTestingController;
  const sent = (suffix: string) => http.expectOne((r) => r.url.endsWith(`/controls/${CONTROL}/${suffix}`)).request;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    api = TestBed.inject(RuleEditorApi);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  it('reads the rules of the champion, or of the version being worked on', () => {
    api.rules(CONTROL, null).subscribe();
    expect(sent('categorization-rules').params.has('version')).toBe(false);

    api.rules(CONTROL, 'v006').subscribe();
    expect(sent('categorization-rules').params.get('version')).toBe('v006');
  });

  it('checks the two formulas in the language of the screen, and saves nothing', () => {
    api.check(CONTROL, { macroFormula: MACRO, submacroFormula: '', ruleId: 12, lang: 'en' }).subscribe();
    const request = sent('categorization-rules/formula/check');
    expect(request.method).toBe('POST');
    expect(request.body).toEqual({ macro_formula: MACRO, submacro_formula: null, rule_id: 12, lang: 'en' });
  });

  it('opens a rule as formulas, from the version being worked on', () => {
    api.open(CONTROL, 7, 'v006', 'fr').subscribe();
    const request = sent('categorization-rules/7/formula');
    expect(request.method).toBe('GET');
    expect([request.params.get('version'), request.params.get('lang')]).toEqual(['v006', 'fr']);
  });

  it('saves a rule in a new version started from the version being worked on', () => {
    api
      .save(CONTROL, { ruleId: 12, create: true, enabled: false, macroFormula: MACRO, submacroFormula: null, makeChampion: false, lang: 'fr' }, 'v006')
      .subscribe();
    expect(sent('categorization-rules/formula').body).toEqual({
      rule_id: 12,
      create: true,
      enabled: false,
      macro_formula: MACRO,
      submacro_formula: null,
      make_champion: false,
      base_version: 'v006',
      lang: 'fr',
    });
  });

  it('leaves the base version out when the champion is the base', () => {
    api
      .save(CONTROL, { ruleId: 3, create: false, enabled: true, macroFormula: MACRO, submacroFormula: null, makeChampion: true, lang: 'fr' }, null)
      .subscribe();
    expect(sent('categorization-rules/formula').body.base_version).toBeNull();
  });

  it('asks the AI about one formula', () => {
    api.assist(CONTROL, 'submacro', "if([PCI]='1','x'").subscribe();
    expect(sent('categorization-rules/formula/assist').body).toEqual({ dimension: 'submacro', formula: "if([PCI]='1','x'" });
  });

  it('reads the columns to propose', () => {
    api.columns(CONTROL, 'v006').subscribe();
    expect(sent('categorization-rules/formula/columns').params.get('version')).toBe('v006');
  });

  it('enables, disables and deletes rules from the version being worked on', () => {
    api.toggle(CONTROL, [2, 4], false, 'v006').subscribe();
    expect(sent('toggle-categorization-rules').body).toEqual({ enabled_rule_ids: [2, 4], make_champion: false, base_version: 'v006' });

    api.remove(CONTROL, 9, true, null).subscribe();
    const removal = sent('categorization-rules/9');
    expect(removal.method).toBe('DELETE');
    expect([removal.params.get('make_champion'), removal.params.has('base_version')]).toEqual(['true', false]);

    api.remove(CONTROL, 9, false, 'v006').subscribe();
    expect(sent('categorization-rules/9').params.get('base_version')).toBe('v006');
  });

  it('checks the columns of the version being worked on', () => {
    api.checkColumns(CONTROL, 'v006').subscribe();
    const request = sent('validate-categorization-rules');
    expect([request.method, request.params.get('version')]).toEqual(['POST', 'v006']);
  });
});
