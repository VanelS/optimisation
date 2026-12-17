import { entryFields } from './entry-fields';

describe('entryFields', () => {
  it('puts the fields a controller reads first, whatever their case, and hides technical columns', () => {
    const fields = entryFields({
      INPUT_SOURCE_NAME: 'entries_od',
      LEDGER_GROUP: 'REEL',
      Accounting_Entry_Comment: 'Frais de courtage',
      ENTITY: 'NX000',
      Isin: null,
      _source_row: 12,
      'Amount BaseCcy M€': -1.25,
    });

    expect(fields.map((f) => [f.name, f.main])).toEqual([
      ['ENTITY', true],
      ['Amount BaseCcy M€', true],
      ['Accounting_Entry_Comment', true],
      ['LEDGER_GROUP', true],
      ['Isin', false],
    ]);
  });

  it('has nothing to show without values', () => {
    expect(entryFields(null)).toEqual([]);
  });
});
