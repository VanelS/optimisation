import { FilenamePatternService } from './filename-pattern.service';

describe('FilenamePatternService', () => {
  const svc = new FilenamePatternService();

  it('turns digit runs into wildcards', () => {
    expect(svc.suggest('JV3_Matisse_2026-05.xlsx')).toBe('JV*_Matisse_*-*.xlsx');
    expect(svc.suggest('perimeters.xlsx')).toBe('perimeters.xlsx');
  });

  it('matches globs case-insensitively and anchored', () => {
    expect(svc.matches('JV*_Matisse_*-*.xlsx', 'jv3_matisse_2026-06.XLSX')).toBe(true);
    expect(svc.matches('JV*_Matisse_*-*.xlsx', 'JV3_Matisse_2026-06.xlsx.bak')).toBe(false);
    expect(svc.matches('report_??.xlsx', 'report_05.xlsx')).toBe(true);
    expect(svc.matches('report_??.xlsx', 'report_5.xlsx')).toBe(false);
  });

  it('treats regex characters literally', () => {
    expect(svc.matches('a.b(1)+.xlsx', 'a.b(1)+.xlsx')).toBe(true);
    expect(svc.matches('a.b.xlsx', 'aXb.xlsx')).toBe(false);
    expect(svc.matches('[x].xlsx', '[x].xlsx')).toBe(true);
  });

  it('suggested pattern matches the next month file', () => {
    const p = svc.suggest('Sections_2026-11.xlsx');
    expect(svc.matches(p, 'Sections_2026-12.xlsx')).toBe(true);
  });
});
