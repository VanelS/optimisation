import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { AnomalyOrigin } from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';

const TEXTS = {
  EXECUTIONS: {
    ORIGINS: {
      HEADING: 'D’où viennent ces anomalies',
      ROWS: 'Écritures concernées : {{count}}',
      FILE: 'fichier déposé : {{file}}',
      FOUND: 'trouvé : {{found}}',
      VALUE_ROWS: '{{value}} : {{count}} écritures',
      MORE: 'et {{count}} autres valeurs',
      MORE_FILE: 'Voir toutes les valeurs (CSV)',
      OWNER: { BUSINESS: 'À corriger dans vos fichiers', TEAM: 'Pour l’équipe Hermès', CHECK: 'Constat à vérifier' },
      NOTE: { SECTION_T_NT: 'La section est déduite de l’activité.' },
      KEY_ABSENT: {
        TITLE: 'Valeurs absentes de {{source}}',
        OPERATION: '{{keyColumn}} est cherché dans la colonne {{sourceColumn}} de {{source}}.',
        ACTION: 'Ajoutez ces valeurs à {{source}}, puis relancez.',
      },
      KEY_FORMAT: { TITLE: 'Valeurs écrites autrement dans {{source}}', OPERATION: 'Différence d’écriture.', ACTION: 'Signalez-le.' },
      BUSINESS_VALUE: { TITLE: 'Valeurs à vérifier', OPERATION: 'Valeur inattendue.', ACTION: 'Vérifiez.' },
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

  async function render(origins: AnomalyOrigin[], moreHref: string | null = null): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('fr', TEXTS);
    translate.use('fr');
    fixture = TestBed.createComponent(AnomalyOrigins);
    fixture.componentRef.setInput('origins', origins);
    fixture.componentRef.setInput('moreHref', moreHref);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('says, for a cause, the file, the lookup, what to do, how many entries and which values', async () => {
    await render([absent]);

    expect(el.querySelector('ul.origins')?.getAttribute('aria-label')).toBe('D’où viennent ces anomalies');
    expect(texts('.origin .title')).toEqual(['Valeurs absentes de accounts']);
    expect(texts('.origin .file')).toEqual(['fichier déposé : Comptes_2026-12.xlsx']);
    expect(texts('.origin .operation')).toEqual(['PCI est cherché dans la colonne Code de accounts.']);
    expect(texts('.origin .action')).toEqual(['Ajoutez ces valeurs à accounts, puis relancez.']);
    expect(texts('.origin .rows')[0]).toContain('Écritures concernées :');
    expect(texts('.origin .rows')[0]).toMatch(/1\s?200/);
    expect(texts('.origin .owner')).toEqual(['À corriger dans vos fichiers']);
    expect(texts('.values .value').map((text) => text?.replace(/[\s\u202f\u00a0]/g, ''))).toEqual(['60512000×1000', '70611000×15']);
    // Read aloud, a value says what its number counts.
    expect(el.querySelector('.values .value')?.getAttribute('aria-label')).toMatch(/^60512000 : 1\s?000 écritures$/);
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

  it('tells the business when a gap is for the team, and what the reference holds when the value is unexpected', async () => {
    const format: AnomalyOrigin = { ...absent, code: 'key_format', owner: 'team', file: null, values: [], more: 0 };
    const finding: AnomalyOrigin = {
      ...absent,
      code: 'business_value',
      owner: 'check',
      values: [{ value: '60110000', rows: 40, found: 'TECHNIQUE' }],
      more: 0,
    };
    await render([format, finding]);

    expect(texts('.origin .owner')).toEqual(['Pour l’équipe Hermès', 'Constat à vérifier']);
    expect(el.querySelectorAll('.origin')[0].querySelector('.file')).toBeNull();
    expect(el.querySelectorAll('.origin')[0].querySelector('.values')).toBeNull();
    expect(texts('.values .value')[0]).toContain('trouvé : TECHNIQUE');
  });

  it('adds what to know about the column, once per column, and renders nothing without origins', async () => {
    const section = { ...absent, column: 'Section_T_NT' };
    await render([section, absent, { ...section, code: 'key_format' }]);
    expect(texts('.origin .note')).toEqual(['La section est déduite de l’activité.']);
    expect(el.querySelectorAll('.origin')[0].querySelector('.note')).not.toBeNull();

    fixture.componentRef.setInput('origins', []);
    await fixture.whenStable();
    expect(el.querySelector('ul.origins')).toBeNull();
  });
});
