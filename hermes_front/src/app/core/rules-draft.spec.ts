import { afterEach, describe, expect, it } from 'vitest';
import { CategorizationRule } from './categorization-expression';
import {
  changeCount,
  draftSummary,
  offeredColumns,
  readStoredDraft,
  rebased,
  ruleChanges,
  sampleValues,
  storeDraft,
  withRemovedBack,
  withRule,
  withStatus,
  withoutRules,
} from './rules-draft';

const rule = (rule_id: number, patch: Partial<CategorizationRule> = {}): CategorizationRule => ({
  rule_id,
  macro_category: 'Fees',
  submacro_category: 'Brokerage',
  conditions: [{ column: 'PCI', op: 'eq', value: `60${rule_id}` }],
  ...patch,
});

const BASE = [rule(1), rule(2), rule(3, { enabled: false }), rule(4)];

describe('rules draft', () => {
  afterEach(() => localStorage.clear());

  it('disabling thirty rules is one draft with thirty status changes, not thirty versions', () => {
    const base = Array.from({ length: 40 }, (_, i) => rule(i + 1));
    const draft = withStatus(base, base.slice(0, 30).map((r) => r.rule_id), false);
    const summary = draftSummary(base, draft);
    expect(summary.disabled).toHaveLength(30);
    expect(changeCount(summary)).toBe(30);
    // Untouched rules are the very objects read from the server.
    expect(draft.slice(30)).toEqual(base.slice(30));
    expect(draft[35]).toBe(base[35]);
  });

  it('tells added, changed, removed, enabled and disabled rules', () => {
    let draft = withRule(BASE, rule(2, { macro_category: 'Other' }));
    draft = withRule(draft, rule(9));
    draft = withStatus(draft, [3], true);
    draft = withStatus(draft, [4, 2], false);
    draft = withoutRules(draft, [1]);
    const summary = draftSummary(BASE, draft);
    expect(summary).toEqual({ added: [9], changed: [2], removed: [1], enabled: [3], disabled: [2, 4] });
    // Rule 2 is edited and disabled: it counts once.
    expect(changeCount(summary)).toBe(5);
    expect([...ruleChanges(summary)]).toEqual([
      [2, 'changed'],
      [3, 'changed'],
      [4, 'changed'],
      [9, 'added'],
    ]);
  });

  it('a change undone leaves no trace', () => {
    const back = withStatus(withStatus(BASE, [1], false), [1], true);
    expect(changeCount(draftSummary(BASE, back))).toBe(0);
    // Same content with fields in another order is not a change either.
    const reordered = { conditions: BASE[0].conditions, submacro_category: 'Brokerage', macro_category: 'Fees', rule_id: 1 };
    expect(changeCount(draftSummary(BASE, withRule(BASE, reordered)))).toBe(0);
  });

  it('keeps the rules in the order of their numbers, a new rule in a free number included', () => {
    const draft = withRule(withoutRules(BASE, [2]), rule(2, { macro_category: 'New' }));
    expect(draft.map((r) => r.rule_id)).toEqual([1, 2, 3, 4]);
    expect(withRemovedBack(BASE, withoutRules(draft, [1, 3])).map((r) => r.rule_id)).toEqual([1, 2, 3, 4]);
  });

  it('survives closing the page, and gives the untouched rules back as the server sent them', () => {
    const draft = withStatus(withRule(BASE, rule(9)), [1], false);
    storeDraft('manual_entries_categorization', { base: 'v012', rules: draft });
    const stored = readStoredDraft('manual_entries_categorization');
    expect(stored?.base).toBe('v012');
    const back = rebased(BASE, stored!.rules);
    expect(back).toEqual(draft);
    expect(back[1]).toBe(BASE[1]);
    expect(back[0]).not.toBe(BASE[0]);
    expect(readStoredDraft('another_control')).toBeNull();
    storeDraft('manual_entries_categorization', null);
    expect(readStoredDraft('manual_entries_categorization')).toBeNull();
  });

  it('ignores a stored draft it cannot read', () => {
    localStorage.setItem('hermes.rules-draft.c1', '{not json');
    expect(readStoredDraft('c1')).toBeNull();
    localStorage.setItem('hermes.rules-draft.c1', JSON.stringify({ rules: 'x' }));
    expect(readStoredDraft('c1')).toBeNull();
  });
});

describe('what the builder offers', () => {
  it('offers the columns the rules use first, then the other columns of the data', () => {
    const rules = [
      rule(1),
      rule(2, {
        conditions: [
          {
            expression_version: 1,
            expression: {
              type: 'binary',
              position: 0,
              op: 'or',
              left: { type: 'call', position: 0, name: 'contains', args: [{ type: 'column', position: 0, value: 'Label' }, { type: 'literal', position: 0, value: 'x' }] },
              right: { type: 'membership', position: 0, value: { type: 'column', position: 0, value: 'Entity' }, items: [{ type: 'literal', position: 0, value: 'A' }] },
            },
          },
        ],
        macro_conditions: [{ column: 'Journal', op: 'eq', value: 'J' }],
      }),
    ];
    expect(offeredColumns(rules, ['Amount', 'PCI', 'Isin', 'Label'])).toEqual(['Entity', 'Journal', 'Label', 'PCI', 'Amount', 'Isin']);
  });

  it('offers the values seen in the sample, the most frequent first', () => {
    const rows = [{ Journal: 'POOL', PCI: '512' }, { Journal: 'OD', PCI: ' 512 ' }, { Journal: 'POOL', PCI: '' }];
    expect(sampleValues(rows)).toEqual({ Journal: ['POOL', 'OD'], PCI: ['512'] });
  });
});
