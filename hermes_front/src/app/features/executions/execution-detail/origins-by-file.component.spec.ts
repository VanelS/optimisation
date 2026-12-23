import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { AnomalyOrigin, FileOrigins } from './anomaly-origins';
import { OriginsByFile } from './origins-by-file.component';

const TEXTS = {
  EXECUTIONS: {
    ORIGINS: {
      FILES: 'KO par fichier source',
      ROWS: '{{count}} écritures',
      UNIT_MANY: 'écritures',
      KEY_ABSENT: { LINE: 'Ajoutez les valeurs manquantes à la colonne {{sourceColumn}}', OPERATION: 'Absentes.' },
      PROCESSING_RULE: { PCI_566: { LINE: 'Renseignez {{sourceColumn}} des comptes 566', OPERATION: 'Règle.' } },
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
  rows: 120,
  valueCount: 1,
  values: [{ value: '60512000', rows: 120, found: null }],
  more: 0,
  owner: 'business',
  checks: ['pci_manquant'],
};
const byRule: AnomalyOrigin = {
  ...absent,
  code: 'processing_rule',
  rule: 'pci_566',
  source: 'mapping_pci_exception',
  file: null,
  sourceColumn: 'PCI_Classification',
  rows: 22,
};

describe('OriginsByFile', () => {
  let fixture: ComponentFixture<OriginsByFile>;
  let el: HTMLElement;
  const texts = (selector: string) => [...el.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, ' ').trim());

  async function render(files: FileOrigins[]): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('fr', TEXTS);
    translate.use('fr');
    fixture = TestBed.createComponent(OriginsByFile);
    fixture.componentRef.setInput('files', files);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('heads each group with the file to open, and lists its causes under it without repeating the file', async () => {
    await render([
      { source: 'accounts', file: 'Comptes_2026-12.xlsx', origins: [absent] },
      { source: 'mapping_pci_exception', file: null, origins: [byRule] },
    ]);

    expect(el.querySelector('ul.files')?.getAttribute('aria-label')).toBe('KO par fichier source');
    expect(texts('.files > li > .file-head')).toEqual(['Comptes_2026-12.xlsx', 'mapping_pci_exception']);
    expect(texts('.files > li:first-child summary .line')).toEqual(['Ajoutez les valeurs manquantes à la colonne Code']);
    expect(texts('.files > li:last-child summary .line')).toEqual(['Renseignez PCI_Classification des comptes 566']);
    expect(el.querySelectorAll('summary .file').length).toBe(0);
  });

  it('gives each cause its count first: the list is read as what to fix, biggest first', async () => {
    await render([{ source: 'accounts', file: 'Comptes_2026-12.xlsx', origins: [absent] }]);

    expect(texts('.files > li summary > :first-child strong')).toEqual(['120']);
    expect(texts('.files > li summary .count .unit')).toEqual(['écritures']);
  });
});
