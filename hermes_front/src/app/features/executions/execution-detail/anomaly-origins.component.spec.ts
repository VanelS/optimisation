import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { AnomalyOrigin } from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';

const TEXTS = {
  EXECUTIONS: {
    ORIGINS: {
      HEADING: 'D’où viennent ces anomalies',
      ROWS: '{{count}} écritures',
      ROW: '{{count}} écriture',
      UNIT_ONE: 'écriture',
      UNIT_MANY: 'écritures',
      SHOW_VALUES: 'Voir les valeurs',
      HIDE_VALUES: 'Masquer les valeurs',
      WHY: 'Pourquoi :',
      CHECK: 'Contrôle KO :',
      CHECKS: 'Contrôles KO :',
      CHECK_REVIEW: 'Contrôle à vérifier :',
      CHECKS_REVIEW: 'Contrôles à vérifier :',
      REVIEW: 'Non bloquant',
      FOUND: 'trouvé : {{found}}',
      VALUE_ROWS: '{{value}} : {{count}} écritures',
      MORE: 'et {{count}} autres valeurs',
      MORE_FILE: 'Voir toutes les valeurs (CSV)',
      OWNER: { TEAM: 'Équipe Hermès', CHECK: 'À vérifier' },
      NOTE: { SECTION_T_NT: 'La section est déduite de l’activité.' },
      KEY_ABSENT: {
        LINE: 'Ajoutez les valeurs manquantes à la colonne {{sourceColumn}}',
        OPERATION: '{{keyColumn}} est cherché dans la colonne {{sourceColumn}} de {{source}}.',
      },
      KEY_FORMAT: { LINE: 'Valeurs écrites autrement : à signaler', OPERATION: 'Différence d’écriture.' },
      BUSINESS_VALUE: { LINE: 'Vérifiez ces écritures', OPERATION: 'Valeur inattendue.' },
    },
  },
};

const absent: AnomalyOrigin = {
  column: 'PCI_Classification',
  code: 'key_absent',
  rule: null,
  source: 'accounts',
  file: 'Comptes_2026-12.xlsx',
  sourceColumn: 'Code',
  keyColumn: 'PCI',
  rows: 1200,
  valueCount: 12,
  values: [
    { value: '60512000', rows: 1000, found: null },
    { value: '70611000', rows: 15, found: null },
  ],
  more: 10,
  owner: 'business',
};

describe('AnomalyOrigins', () => {
  let fixture: ComponentFixture<AnomalyOrigins>;
  let el: HTMLElement;
  const texts = (selector: string) => [...el.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, ' ').trim());

  async function render(origins: AnomalyOrigin[], moreHref: string | null = null, showFile = true): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('fr', TEXTS);
    translate.use('fr');
    fixture = TestBed.createComponent(AnomalyOrigins);
    fixture.componentRef.setInput('origins', origins);
    fixture.componentRef.setInput('moreHref', moreHref);
    fixture.componentRef.setInput('showFile', showFile);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('gives one line per cause: what to do, in which file, for how many entries', async () => {
    await render([absent]);

    expect(el.querySelector('ul.origins')?.getAttribute('aria-label')).toBe('D’où viennent ces anomalies');
    expect(texts('.origin summary .line')).toEqual(['Ajoutez les valeurs manquantes à la colonne Code']);
    expect(texts('.origin summary .file')).toEqual(['Comptes_2026-12.xlsx']);
    expect(texts('.origin summary .rows')[0]).toMatch(/^1\s?200 écritures$/);
    // Correcting their files is the usual case: only the exceptions carry a label.
    expect(el.querySelectorAll('.origin .owner').length).toBe(0);
  });

  it('keeps the values and the reason behind the line, closed until asked', async () => {
    await render([absent]);

    const details = el.querySelector<HTMLDetailsElement>('.origin details');
    expect(details?.open).toBe(false);
    expect(texts('.origin .why')).toEqual(['Pourquoi : PCI est cherché dans la colonne Code de accounts.']);
    expect(texts('.values .value').map((text) => text?.replace(/[\s\u202f\u00a0]/g, ''))).toEqual(['60512000×1000', '70611000×15']);
    // Read aloud, a value says what its number counts.
    expect(el.querySelector('.values .value')?.getAttribute('aria-label')).toMatch(/^60512000 : 1\s?000 écritures$/);
  });

  it('leaves the file out when the list is already under it, and says which checks a cause explains', async () => {
    await render([{ ...absent, checks: ['pci_manquant'] }, { ...absent, code: 'business_value', checks: ['pci_manquant', 'pci_bis'] }], null, false);

    expect(el.querySelectorAll('.origin summary .file').length).toBe(0);
    expect(texts('.origin .checks')).toEqual(['Contrôle KO : pci_manquant', 'Contrôles KO : pci_manquant, pci_bis']);
  });

  it('marks a cause that only explains checks to review: it blocks nothing', async () => {
    await render(
      [
        { ...absent, checks: ['pci_manquant'] },
        { ...absent, column: 'Operator_Name', checks: ['operator_name_missing'], review: true },
      ],
      null,
      false,
    );

    const lines = [...el.querySelectorAll('.origin summary')];
    expect(lines.map((line) => line.querySelector('.review')?.textContent?.trim() ?? null)).toEqual([null, 'Non bloquant']);
    expect(texts('.origin .checks')).toEqual(['Contrôle KO : pci_manquant', 'Contrôle à vérifier : operator_name_missing']);
  });

  it('leads each cause with its count, written large, when it lists what to fix', async () => {
    await render([absent, { ...absent, code: 'key_format', rows: 1, review: true }]);
    fixture.componentRef.setInput('prominent', true);
    await fixture.whenStable();

    expect(texts('.origin summary .count strong')[0]).toMatch(/^1\s?200$/);
    expect(texts('.origin summary .count .unit')).toEqual(['écritures', 'écriture']);
    // The count is said once: the line at the end of the row leaves its place to the way in to the values.
    expect(el.querySelector('.origin summary .rows')).toBeNull();
    expect(texts('.origin summary .toggle .show')).toEqual(['Voir les valeurs', 'Voir les valeurs']);
    // What blocks is counted in the tone of a KO, what is only to review in the tone of a warning.
    expect([...el.querySelectorAll('.origin summary .count')].map((count) => count.classList.contains('review'))).toEqual([false, true]);
  });

  it('says one entry in the singular', async () => {
    await render([{ ...absent, rows: 1 }]);

    expect(texts('.origin summary .rows')).toEqual(['1 écriture']);
  });

  it('says how many values are not listed, with the file that has them all', async () => {
    await render([absent], '/api/executions/R1/artifacts/anomaly_origins.csv');

    expect(texts('.values .more')[0]).toContain('et 10 autres valeurs');
    const link = el.querySelector<HTMLAnchorElement>('.values .more a');
    expect(link?.getAttribute('href')).toBe('/api/executions/R1/artifacts/anomaly_origins.csv');
    expect(link?.textContent?.trim()).toBe('Voir toutes les valeurs (CSV)');
  });

  it('has no link to the file when the run has none, and no "others" when every value is listed', async () => {
    await render([absent, { ...absent, code: 'business_value', more: 0 }]);

    expect(el.querySelectorAll('.values .more a').length).toBe(0);
    expect(el.querySelectorAll('.values .more').length).toBe(1);
  });

  it('labels a gap for the team and a finding to check, and says what the reference holds for an unexpected value', async () => {
    const format: AnomalyOrigin = { ...absent, code: 'key_format', owner: 'team', file: null, values: [], more: 0 };
    const finding: AnomalyOrigin = {
      ...absent,
      code: 'business_value',
      owner: 'check',
      values: [{ value: '60110000', rows: 40, found: 'TECHNIQUE' }],
      more: 0,
    };
    await render([format, finding]);

    expect(texts('.origin summary .owner')).toEqual(['Équipe Hermès', 'À vérifier']);
    // No file kept for the source in the run: the source's name stands for it.
    expect(texts('.origin summary .file')[0]).toBe('accounts');
    expect(el.querySelectorAll('.origin')[0].querySelector('.values')).toBeNull();
    expect(texts('.values .value')[0]).toContain('trouvé : TECHNIQUE');
  });

  it('adds what to know about the column to the reason of each of its causes, and renders nothing without origins', async () => {
    const section = { ...absent, column: 'Section_T_NT' };
    await render([section, absent, { ...section, code: 'key_format' }]);
    expect(texts('.origin .note')).toEqual(['La section est déduite de l’activité.', 'La section est déduite de l’activité.']);
    expect(el.querySelectorAll('.origin')[1].querySelector('.note')).toBeNull();

    fixture.componentRef.setInput('origins', []);
    await fixture.whenStable();
    expect(el.querySelector('ul.origins')).toBeNull();
  });
});
