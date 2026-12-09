import { formatCondition, mergeRules, ruleMode, toControlRule } from './rule-suggestion';

describe('rule suggestion helpers', () => {
  it('accepts exactly one non-empty composition', () => {
    expect(ruleMode({ name: 'a', all_of: [{ column: 'x', op: 'not_null' }], any_of: [] })).toBe('all_of');
    expect(ruleMode({ name: 'a', all_of: [{ column: 'x', op: 'not_null' }], none_of: [{ column: 'y', op: 'is_null' }] })).toBeNull();
    expect(ruleMode({ name: 'a' })).toBeNull();
  });

  it('builds an engine rule without LLM-only keys', () => {
    expect(
      toControlRule({
        name: ' AMOUNT_TOO_HIGH ',
        rationale: 'why',
        any_of: [
          { column: 'amount', op: 'gt', value: 1000 },
          { column: 'a', op: 'col_eq', other_column: 'b', value: null },
          { column: 'c', op: 'not_null' },
        ],
      }),
    ).toEqual({
      name: 'AMOUNT_TOO_HIGH',
      status: 'ko',
      enabled: true,
      any_of: [
        { column: 'amount', op: 'gt', value: 1000 },
        { column: 'a', op: 'col_eq', other_column: 'b' },
        { column: 'c', op: 'not_null' },
      ],
    });
    expect(toControlRule({ name: 'x' })).toBeNull();
  });

  it('merges into process_control.rules without mutating the definition', () => {
    const def = { control_id: 'c', process_control: { identity_columns: ['id'], rules: [{ name: 'A', status: 'ko' }, { name: 'B' }] } };
    const merged = mergeRules(def, [{ name: 'B', status: 'ok' }, { name: 'C' }]);
    expect(merged['process_control']).toEqual({
      identity_columns: ['id'],
      rules: [{ name: 'A', status: 'ko' }, { name: 'B', status: 'ok' }, { name: 'C' }],
    });
    expect(def.process_control.rules).toHaveLength(2);
    expect(mergeRules({}, [{ name: 'Z' }])).toEqual({ process_control: { rules: [{ name: 'Z' }] } });
  });

  it('formats conditions for display', () => {
    expect(formatCondition({ column: 'amount', op: 'gt', value: 1000 })).toBe('amount gt 1000');
    expect(formatCondition({ column: 'a', op: 'col_eq', other_column: 'b' })).toBe('a col_eq b');
    expect(formatCondition({ column: 's', op: 'in', value: ['OK', 'KO'] })).toBe('s in [OK, KO]');
    expect(formatCondition({ column: 's', op: 'is_null' })).toBe('s is_null');
  });
});
