import { ReferenceChange, changeSides, describeRow } from './reference-tables.models';

describe('reference tables diff text', () => {
  it('describes a row without its blank cells or the Active flag', () => {
    expect(describeRow({ Section: '2F1', Comment: '', Service: 'HP', Active: 'True' })).toBe('Section: 2F1 · Service: HP');
    expect(describeRow(null)).toBe('');
  });

  it('shows only the changed cells of an edit, blanks included', () => {
    const change: ReferenceChange = {
      sheet: 'DefaultService_BU_Section',
      change: 'changed',
      key: 'Section = 2F1',
      before: { Section: '2F1', Service: 'CMFR', Comment: 'CMFR - 2F1', Active: 'True' },
      after: { Section: '2F1', Service: 'HP', Comment: '', Active: 'True' },
      columns: ['Service', 'Comment'],
    };
    expect(changeSides(change)).toEqual({ before: 'Service: CMFR · Comment: CMFR - 2F1', after: 'Service: HP · Comment: ∅' });
  });

  it('shows the whole row of an added or removed rule', () => {
    const row = { Entity: 'NX', 'Default Service': 'CMF', Active: 'True' };
    expect(changeSides({ sheet: 's', change: 'added', key: 'k', before: null, after: row })).toEqual({
      before: '',
      after: 'Entity: NX · Default Service: CMF',
    });
  });
});
