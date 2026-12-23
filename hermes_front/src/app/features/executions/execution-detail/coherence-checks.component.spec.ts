import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { CoherenceChecks, checkLabel } from './coherence-checks.component';
import { CoherenceCheck } from './fused-gate';

describe('CoherenceChecks', () => {
  let fixture: ComponentFixture<CoherenceChecks>;
  let el: HTMLElement;
  const show = async (checks: CoherenceCheck[]) => {
    fixture.componentRef.setInput('checks', checks);
    await fixture.whenStable();
  };
  const cells = (key: string) => [...el.querySelectorAll(`tr[data-check="${key}"] > *`)].map((c) => c.textContent?.replace(/\s+/g, ' ').trim());

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(CoherenceChecks);
    el = fixture.nativeElement as HTMLElement;
  });

  it('lists each check with whether it blocks, its entries and what to do', async () => {
    await show([
      { key: 'pci_missing', columns: ['PCI_Classification'], status: 'ko', rows: 3, escalated: false },
      { key: 'operator_name_missing', columns: ['Operator_Name'], status: 'pending', rows: 1200, escalated: false },
    ]);

    expect(cells('pci_missing')).toEqual([
      'EXECUTIONS.CHECKS.ITEM.PCI_MISSING.LABEL',
      'EXECUTIONS.CHECKS.BLOCKING',
      '3',
      'EXECUTIONS.CHECKS.ITEM.PCI_MISSING.ACTION',
    ]);
    expect(cells('operator_name_missing')[1]).toBe('EXECUTIONS.CHECKS.TO_REVIEW');
    expect(cells('operator_name_missing')[2]).toMatch(/^1.200$/);
    expect(el.querySelector('tr[data-check="pci_missing"] .chip-ko')).not.toBeNull();
    expect(el.querySelector('tr[data-check="operator_name_missing"] .chip-warn')).not.toBeNull();
  });

  it('says why a check to review blocks this run', async () => {
    await show([{ key: 'four_eyes', columns: ['Operator_ID', 'Validator_ID'], status: 'ko', rows: 7, escalated: true }]);

    expect(cells('four_eyes')[1]).toBe('EXECUTIONS.CHECKS.BLOCKING EXECUTIONS.CHECKS.ESCALATED');
  });

  it('shows a check it has no text for by its key, with the general advice for its status', async () => {
    await show([
      { key: 'controle_ajoute_demain', columns: ['X'], status: 'ko', rows: 2, escalated: false },
      { key: 'autre_controle', columns: ['Y'], status: 'pending', rows: 1, escalated: false },
    ]);

    expect(cells('controle_ajoute_demain')).toEqual(['controle_ajoute_demain', 'EXECUTIONS.CHECKS.BLOCKING', '2', 'EXECUTIONS.CHECKS.ACTION_BLOCKING']);
    expect(cells('autre_controle')[3]).toBe('EXECUTIONS.CHECKS.ACTION_TO_REVIEW');
  });

  it('opens the causes of a check right under it, when the page gives some', async () => {
    const cause = {
      column: 'Operator_Name',
      code: 'key_absent',
      rule: null,
      source: 'mapping_user_department',
      file: 'users.xlsx',
      sourceColumn: 'windowsaccount',
      keyColumn: 'Operator_ID',
      rows: 1200,
      valueCount: 1,
      values: [],
      more: 0,
      owner: 'business' as const,
    };
    fixture.componentRef.setInput('origins', { operator_name_missing: [cause] });
    await show([
      { key: 'pci_missing', columns: ['PCI_Classification'], status: 'ko', rows: 3, escalated: false },
      { key: 'operator_name_missing', columns: ['Operator_Name'], status: 'pending', rows: 1200, escalated: false },
    ]);

    const causes = [...el.querySelectorAll('tr.causes')];
    expect(causes.map((tr) => tr.getAttribute('data-causes'))).toEqual(['operator_name_missing']);
    expect(causes[0].querySelector('hermes-anomaly-origins')?.textContent).toContain('EXECUTIONS.ORIGINS.KEY_ABSENT.LINE');
  });

  it('names under a check the rule of the control that judged its entries KO, and opens the rows of that rule', async () => {
    const asked: string[] = [];
    fixture.componentInstance.ruleRows.subscribe((name) => asked.push(name));
    fixture.componentRef.setInput('rules', { typology_missing: [{ rule_name: 'pci_manquant', n_ko: 2710 }] });
    await show([
      { key: 'typology_missing', columns: ['Account_Typology'], status: 'ko', rows: 2710, escalated: false },
      { key: 'department_missing', columns: ['Department'], status: 'ko', rows: 23, escalated: false },
    ]);

    // Only the check a rule accounts for gets the line: the other one stays a single row.
    expect([...el.querySelectorAll('tr.causes')].map((tr) => tr.getAttribute('data-causes'))).toEqual(['typology_missing']);
    const judged = el.querySelector('tr[data-causes="typology_missing"] .judged')!;
    expect(judged.textContent).toContain('EXECUTIONS.CHECKS.JUDGED_BY');
    expect(judged.textContent?.replace(/\s+/g, ' ')).toMatch(/pci_manquant 2.710 STATUS\.KO/);

    judged.querySelector<HTMLButtonElement>('button[data-rule="pci_manquant"]')!.click();
    expect(asked).toEqual(['pci_manquant']);
  });

  it('draws nothing when no check found an entry', async () => {
    await show([]);

    expect(el.querySelector('table')).toBeNull();
  });
});

describe('checkLabel', () => {
  it('names a check that has its own texts, and leaves any other key the back declares to be shown as it is', () => {
    expect(checkLabel('pci_missing')).toBe('EXECUTIONS.CHECKS.ITEM.PCI_MISSING.LABEL');
    expect(checkLabel('a_check_added_later')).toBeNull();
  });
});
