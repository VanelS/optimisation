import { RangeService } from './range.service';

describe('RangeService', () => {
  const svc = new RangeService();

  it('converts column letters both ways', () => {
    expect(svc.colLetter(0)).toBe('A');
    expect(svc.colLetter(25)).toBe('Z');
    expect(svc.colLetter(26)).toBe('AA');
    expect(svc.colLetter(701)).toBe('ZZ');
    expect(svc.colLetter(702)).toBe('AAA');
    for (const i of [0, 7, 25, 26, 51, 701, 702, 1000]) expect(svc.colIndex(svc.colLetter(i))).toBe(i);
  });

  it('parses and formats A1 ranges', () => {
    expect(svc.parseRange('A4:H42')).toEqual({ r0: 3, c0: 0, r1: 41, c1: 7 });
    expect(svc.parseRange(' h42:a4 ')).toEqual({ r0: 3, c0: 0, r1: 41, c1: 7 });
    expect(svc.parseRange('A0:B2')).toBeNull();
    expect(svc.parseRange('A1')).toBeNull();
    expect(svc.parseRange('A1:B2;DROP')).toBeNull();
    expect(svc.parseRange(null)).toBeNull();
    expect(svc.formatRange({ r0: 2, c0: 26, r1: 12, c1: 27 })).toBe('AA3:AB13');
  });

  it('slugs labels', () => {
    expect(svc.slug('Book managers (FDI) — Écarts')).toBe('book_managers_fdi_ecarts');
    expect(svc.slug('  --  ')).toBe('');
  });

  it('formats cells for display', () => {
    expect(svc.formatCell('')).toBe('');
    expect(svc.formatCell(null)).toBe('');
    expect(svc.formatCell('JV240500')).toBe('JV240500');
    expect(svc.formatCell(1234.567, 'en')).toBe('1,234.57');
  });

  it('extracts a table: header row, data rows, inferred types, padded cells', () => {
    const rows = [
      ['Title', '', ''],
      ['Account', '', 'Amount'],
      ['3010000', 'x', 10.5],
      ['3741100', '', 20],
      ['4011000'],
    ];
    const t = svc.extractTable(rows, { r0: 1, c0: 0, r1: 10, c1: 2 });
    expect(t.cols).toEqual([
      { name: 'Account', type: 'texte' },
      { name: 'B', type: 'texte' },
      { name: 'Amount', type: 'nombre' },
    ]);
    expect(t.rows).toEqual([
      ['3010000', 'x', 10.5],
      ['3741100', '', 20],
      ['4011000', '', ''],
    ]);
  });
});
