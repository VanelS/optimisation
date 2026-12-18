import { describe, expect, it } from 'vitest';
import { matchFiles, matchScore, nameTokens } from './source-matching';

const ACCEPTED = ['.xlsx', '.xlsm', '.xlsb', '.csv', '.dset'];
const OD_SOURCES = [
  'entries_od',
  'accounts',
  'accounting_entities',
  'perimeters',
  'excluded_sections',
  'fx_rates',
  'mapping_pci_exception',
  'mapping_section_exception',
  'mapping_user_department',
  'mapping_app_description',
];

describe('nameTokens', () => {
  it('drops dates, versions, extension and plural', () => {
    expect(nameTokens('Account_List-2026-11_v3.xlsx')).toEqual(['account', 'list']);
    expect(nameTokens('ExcludedSections.csv')).toEqual(['excluded', 'section']);
    expect(nameTokens('Entrées OD novembre.xlsb')).toEqual(['entree', 'od', 'novembre']);
  });
});

describe('matchScore', () => {
  it('is high when every word of the source is in the file name', () => {
    expect(matchScore('Entries_OD_2026-11.csv', 'entries_od')).toBe(1);
    expect(matchScore('FX rates 30-11.xlsx', 'fx_rates')).toBe(1);
    expect(matchScore('Account_List.xlsx', 'accounts')).toBeGreaterThan(0.9);
    expect(matchScore('Perimeter.xlsx', 'fx_rates')).toBe(0);
  });
});

describe('matchFiles', () => {
  it('pairs a whole folder with its sources, one file per source', () => {
    const files = [
      'Entries_OD_2026-11.csv',
      'Account_List.xlsx',
      'accounting entities.xlsx',
      'Perimeters 2026.xlsx',
      'excluded_sections.csv',
      'FX_rates.xlsx',
      'Mapping PCI exception.xlsx',
      'notes.txt',
      'Old export.xlsx',
    ];
    const byFile = Object.fromEntries(matchFiles(files, OD_SOURCES, ACCEPTED).map((m) => [m.fileName, m]));
    expect(byFile['Entries_OD_2026-11.csv'].source).toBe('entries_od');
    expect(byFile['Account_List.xlsx'].source).toBe('accounts');
    expect(byFile['accounting entities.xlsx'].source).toBe('accounting_entities');
    expect(byFile['Perimeters 2026.xlsx'].source).toBe('perimeters');
    expect(byFile['excluded_sections.csv'].source).toBe('excluded_sections');
    expect(byFile['FX_rates.xlsx'].source).toBe('fx_rates');
    expect(byFile['Mapping PCI exception.xlsx']).toMatchObject({ source: 'mapping_pci_exception', confidence: 'sure' });
    expect(byFile['notes.txt']).toMatchObject({ source: null, unsupported: true, confidence: 'none' });
    expect(byFile['Old export.xlsx']).toMatchObject({ source: null, confidence: 'none' });
  });

  it('never gives the same source to two files: the better name wins', () => {
    const matches = matchFiles(['fx_rates.csv', 'fx_rates_old_backup.csv'], ['fx_rates'], ACCEPTED);
    expect(matches.map((m) => m.source)).toEqual(['fx_rates', null]);
  });

  it('asks for a check when the name is only close', () => {
    const [m] = matchFiles(['Acount list draft.xlsx'], ['accounts'], ACCEPTED);
    expect(m.source).toBe('accounts');
    expect(m.confidence).toBe('check');
  });
});
