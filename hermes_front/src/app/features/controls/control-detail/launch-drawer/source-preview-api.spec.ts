import { describe, expect, it } from 'vitest';
import { SourcePreview, readOptionsFor } from './source-preview-api';

const csv = (over: Partial<SourcePreview> = {}): SourcePreview => ({
  mode: 'csv',
  columns: ['Key', 'Amount'],
  rows: [['K1', '12,5']],
  truncated: false,
  separator: ';',
  detected_separator: ';',
  declared_separator: ',',
  encoding: 'utf-8-sig',
  ...over,
});

describe('readOptionsFor', () => {
  it('sends the separator only when it differs from the declared one', () => {
    expect(readOptionsFor(csv(), null)).toEqual({ separator: ';' });
    expect(readOptionsFor(csv({ separator: ',' }), null)).toBeNull();
  });
  it('sends a chosen encoding', () => {
    expect(readOptionsFor(csv({ separator: ',' }), 'cp1252')).toEqual({ encoding: 'cp1252' });
  });
  it('sends nothing for a workbook or without a preview', () => {
    expect(readOptionsFor({ ...csv(), mode: 'xlsx' }, 'cp1252')).toBeNull();
    expect(readOptionsFor(null, null)).toBeNull();
  });
});
