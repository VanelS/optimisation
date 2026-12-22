import { describe, expect, it } from 'vitest';
import {
  CategorizationCondition,
  CategorizationRule,
  ExpressionNode,
  validateCondition,
} from './categorization-expression';
import {
  BuilderCondition,
  BuilderGroup,
  BuilderNode,
  builtRule,
  conditionProblem,
  conditionsFromTree,
  isAdvancedRule,
  newCondition,
  operatorsFor,
  shownSubmacro,
  smallestFreeId,
  treeFromConditions,
  treeProblem,
} from './rule-builder';

const cond = (patch: Partial<BuilderCondition>): BuilderCondition => ({ ...newCondition(), ...patch });
const group = (mode: BuilderGroup['mode'], ...children: BuilderNode[]): BuilderGroup => ({ kind: 'group', mode, children });
const col = (value: string): ExpressionNode => ({ type: 'column', position: 0, value });
const lit = (value: string | number): ExpressionNode => ({ type: 'literal', position: 0, value });
const call = (name: string, ...args: ExpressionNode[]): ExpressionNode => ({ type: 'call', position: 0, name, args });
const not = (operand: ExpressionNode): ExpressionNode => ({ type: 'unary', position: 0, op: 'not', operand });
const bin = (op: string, left: ExpressionNode, right: ExpressionNode): ExpressionNode => ({ type: 'binary', position: 0, op, left, right });
const expr = (expression: ExpressionNode): CategorizationCondition => ({ expression_version: 1, expression });

describe('rule builder: tree to stored conditions', () => {
  it('writes plain conditions joined by "all" as legacy conditions, the readable form', () => {
    const tree = group(
      'all',
      cond({ column: 'Journal', operator: 'eq', value: 'POOL' }),
      cond({ column: 'Label', operator: 'contains', value: 'CASH' }),
      cond({ column: 'PCI', operator: 'starts_with', value: '512' }),
      cond({ column: 'Entity', operator: 'in', values: ['NX000', ' NX001 ', ''] }),
      cond({ column: 'Isin', operator: 'empty' }),
      cond({ column: 'Isin', operator: 'not_empty' }),
      cond({ column: 'Entity', operator: 'neq', value: 'NX999' }),
    );
    expect(conditionsFromTree(tree)).toEqual([
      { column: 'Journal', op: 'eq', value: 'POOL' },
      { column: 'Label', op: 'contains', value: 'CASH' },
      { column: 'PCI', op: 'starts_with', value: '512' },
      { column: 'Entity', op: 'in', value: ['NX000', 'NX001'] },
      { column: 'Isin', op: 'eq', value: '' },
      { column: 'Isin', op: 'neq', value: '' },
      { column: 'Entity', op: 'neq', value: 'NX999' },
    ]);
  });

  it('writes what a legacy condition cannot say as an expression, texts with texts and numbers with numbers', () => {
    const tree = group(
      'all',
      cond({ column: 'Label', operator: 'not_contains', value: 'swap' }),
      cond({ column: 'PCI', operator: 'not_starts_with', value: '601' }),
      cond({ column: 'Label', transform: 'len', operator: 'gt', value: '3' }),
      cond({ column: 'Label', transform: 'find', transformArg: 'sw', operator: 'gte', value: '1' }),
      cond({ column: 'PCI', transform: 'right', transformArg: '2', operator: 'eq', value: '00' }),
      cond({ column: 'PCI', transform: 'left', transformArg: '3', operator: 'in', values: ['601', '602'] }),
    );
    expect(conditionsFromTree(tree)).toEqual([
      expr(not(call('contains', col('Label'), lit('swap')))),
      expr(bin('<>', call('left', col('PCI'), lit(3)), lit('601'))),
      expr(bin('>', call('len', col('Label')), lit(3))),
      expr(bin('>=', call('find', col('Label'), lit('sw')), lit(1))),
      expr(bin('=', call('right', col('PCI'), lit(2)), lit('00'))),
      expr({ type: 'membership', position: 0, value: call('left', col('PCI'), lit(3)), items: [lit('601'), lit('602')] }),
    ]);
  });

  it('writes A and (B or C): the plain condition stays legacy, the group is one expression', () => {
    const tree = group(
      'all',
      cond({ column: 'Journal', operator: 'eq', value: 'POOL' }),
      group('any', cond({ column: 'PCI', operator: 'starts_with', value: '512' }), cond({ column: 'Entity', operator: 'eq', value: 'NX000' })),
    );
    expect(conditionsFromTree(tree)).toEqual([
      { column: 'Journal', op: 'eq', value: 'POOL' },
      expr(bin('or', bin('=', call('left', col('PCI'), lit(3)), lit('512')), bin('=', col('Entity'), lit('NX000')))),
    ]);
  });

  it('writes "none of A, B" as not (A or B), and a rule that is one group as one expression', () => {
    const none = group('none', cond({ column: 'Entity', operator: 'eq', value: 'NX000' }), cond({ column: 'Label', operator: 'contains', value: 'swap' }));
    expect(conditionsFromTree(none)).toEqual([expr(not(bin('or', bin('=', col('Entity'), lit('NX000')), call('contains', col('Label'), lit('swap')))))]);
    const any = group('any', cond({ column: 'A', operator: 'eq', value: '1' }), group('all', cond({ column: 'B', operator: 'eq', value: '2' }), cond({ column: 'C', operator: 'empty' })));
    expect(conditionsFromTree(any)).toEqual([expr(bin('or', bin('=', col('A'), lit('1')), bin('and', bin('=', col('B'), lit('2')), call('isempty', col('C')))))]);
  });

  it('only writes conditions the front and the back accept', () => {
    const tree = group(
      'all',
      cond({ column: 'A', operator: 'neq', value: 'x' }),
      group('none', cond({ column: 'B', transform: 'len', operator: 'lte', value: '10' }), cond({ column: 'C', operator: 'not_in', values: ['1'] })),
    );
    for (const condition of conditionsFromTree(tree)) expect(validateCondition(condition)).toBeNull();
  });
});

describe('rule builder: stored conditions to tree', () => {
  it('reads back what it wrote', () => {
    const trees = [
      group('all', cond({ column: 'Journal', operator: 'eq', value: 'POOL' }), cond({ column: 'Isin', operator: 'not_empty' })),
      group(
        'all',
        cond({ column: 'Journal', operator: 'eq', value: 'POOL' }),
        group('any', cond({ column: 'PCI', operator: 'starts_with', value: '512' }), cond({ column: 'Label', transform: 'len', operator: 'gt', value: '3' })),
        cond({ column: 'Label', operator: 'not_contains', value: 'swap' }),
      ),
      group('none', cond({ column: 'Entity', operator: 'in', values: ['A', 'B'] }), cond({ column: 'PCI', transform: 'right', transformArg: '2', operator: 'neq', value: '00' })),
      group('any', cond({ column: 'A', operator: 'not_starts_with', value: '6' }), group('none', cond({ column: 'B', operator: 'empty' }), cond({ column: 'C', operator: 'eq', value: 'x' }))),
    ];
    for (const tree of trees) expect(treeFromConditions(conditionsFromTree(tree))).toEqual(tree);
  });

  it('reads the conditions of an imported formula', () => {
    // if([Entity]='NX000' or contains([Label],'swap'), …)
    expect(treeFromConditions([expr(bin('or', bin('=', col('Entity'), lit('NX000')), call('contains', col('Label'), lit('swap'))))])).toEqual(
      group('any', cond({ column: 'Entity', operator: 'eq', value: 'NX000' }), cond({ column: 'Label', operator: 'contains', value: 'swap' })),
    );
    // left([PCI],3)='512' and not isempty([Isin]) and in([Entity],'A, B',',') and not ([X]='1' and [Y]='2')
    const imported = bin(
      'and',
      bin('and', bin('and', bin('=', call('left', col('PCI'), lit(3)), lit('512')), not(call('isempty', col('Isin')))), call('in', col('Entity'), lit('A, B'), lit(','))),
      not(bin('and', bin('=', col('X'), lit('1')), bin('=', col('Y'), lit('2')))),
    );
    expect(treeFromConditions([expr(imported)])).toEqual(
      group(
        'all',
        cond({ column: 'PCI', operator: 'starts_with', value: '512' }),
        cond({ column: 'Isin', operator: 'not_empty' }),
        cond({ column: 'Entity', operator: 'in', values: ['A', 'B'] }),
        group('none', group('all', cond({ column: 'X', operator: 'eq', value: '1' }), cond({ column: 'Y', operator: 'eq', value: '2' }))),
      ),
    );
  });

  it('keeps as it is what it does not draw: two columns compared, a calculation, an unknown operator', () => {
    const twoColumns = expr(bin('=', col('A'), col('B')));
    const calculation = expr(bin('>', bin('+', call('len', col('A')), lit(1)), lit(3)));
    const textOrder = expr(bin('>', col('Amount'), lit('100')));
    const legacy: CategorizationCondition = { column: 'A', op: 'between', value: '1' };
    const stored = [twoColumns, calculation, textOrder, legacy, { column: 'Journal', op: 'eq', value: 'POOL' }];
    const tree = treeFromConditions(stored);
    expect(tree.children.map((child) => child.kind)).toEqual(['raw', 'raw', 'raw', 'raw', 'condition']);
    expect(conditionsFromTree(tree)).toEqual(stored);
    // Inside a group too.
    const mixed = [expr(bin('or', bin('=', col('A'), col('B')), bin('=', col('C'), lit('1'))))];
    expect(conditionsFromTree(treeFromConditions(mixed))).toEqual(mixed);
  });

  it('never offers a number comparison on a text: columns are read as text', () => {
    expect(operatorsFor('none')).not.toContain('gt');
    expect(operatorsFor('left')).not.toContain('lt');
    expect(operatorsFor('len')).toEqual(['eq', 'neq', 'gt', 'gte', 'lt', 'lte']);
    expect(conditionProblem(cond({ column: 'A', operator: 'gt', value: '3' }))).toBe('CONTROLS.RULE_BUILDER.ERR_OPERATOR');
  });
});

describe('rule builder: what keeps a rule from being saved', () => {
  it('names the first problem', () => {
    expect(treeProblem(group('all'))).toBe('CONTROLS.RULE_BUILDER.ERR_EMPTY');
    expect(treeProblem(group('all', cond({ operator: 'eq', value: 'x' })))).toBe('CONTROLS.RULE_BUILDER.ERR_COLUMN');
    expect(treeProblem(group('all', cond({ column: 'A', operator: 'eq' })))).toBe('CONTROLS.RULE_BUILDER.ERR_VALUE');
    expect(treeProblem(group('all', cond({ column: 'A', operator: 'in', values: [' '] })))).toBe('CONTROLS.RULE_BUILDER.ERR_LIST');
    expect(treeProblem(group('all', cond({ column: 'A', transform: 'len', operator: 'gt', value: 'abc' })))).toBe('CONTROLS.RULE_BUILDER.ERR_NUMBER');
    expect(treeProblem(group('all', cond({ column: 'A', transform: 'left', transformArg: 'x', operator: 'eq', value: 'a' })))).toBe('CONTROLS.RULE_BUILDER.ERR_COUNT');
    expect(treeProblem(group('all', cond({ column: 'A', transform: 'find', operator: 'gt', value: '0' })))).toBe('CONTROLS.RULE_BUILDER.ERR_FIND');
    expect(treeProblem(group('all', cond({ column: 'A', operator: 'empty' }), group('any')))).toBe('CONTROLS.RULE_BUILDER.ERR_GROUP');
    expect(treeProblem(group('all', cond({ column: 'A', operator: 'empty' }), group('none', cond({ column: 'B', operator: 'eq', value: '1' }))))).toBeNull();
  });
});

describe('rule builder: the rule itself', () => {
  it('gives a new rule the smallest number no rule uses', () => {
    expect(smallestFreeId([])).toBe(1);
    expect(smallestFreeId([{ rule_id: 1 }, { rule_id: 2 }, { rule_id: 4 }])).toBe(3);
    expect(smallestFreeId([{ rule_id: 2 }, { rule_id: 3 }])).toBe(1);
    expect(smallestFreeId([{ rule_id: 1 }, { rule_id: 2 }])).toBe(3);
  });

  it('saves a rule without a sub-macro as a rule of the second pass', () => {
    const conditions: CategorizationCondition[] = [{ column: 'Entity', op: 'eq', value: 'NX000' }];
    expect(builtRule({ rule_id: 6, enabled: true, macro: ' Valuation ', submacro: ' ', conditions })).toEqual({
      rule_id: 6,
      enabled: true,
      macro_category: 'Valuation',
      submacro_category: 'Missing',
      conditions,
      macro_only: true,
    });
    const both = builtRule({ rule_id: 6, enabled: false, macro: 'Fees', submacro: 'Brokerage', conditions });
    expect(both).toEqual({ rule_id: 6, enabled: false, macro_category: 'Fees', submacro_category: 'Brokerage', conditions });
    expect(shownSubmacro({ ...both, submacro_category: 'Missing', macro_only: true })).toBe('');
    expect(shownSubmacro(both)).toBe('Brokerage');
  });

  it('drops the trees of the formulas of an imported rule: the engine would evaluate them instead of the conditions', () => {
    const built = builtRule({ rule_id: 7, enabled: true, macro: 'Funding', submacro: 'Swaps', conditions: [] });
    expect(Object.keys(built)).toEqual(['rule_id', 'enabled', 'macro_category', 'submacro_category', 'conditions']);
  });

  it('leaves to the JSON a rule its conditions do not describe alone', () => {
    const rule: CategorizationRule = { rule_id: 1, macro_category: 'M', submacro_category: 'S', conditions: [] };
    expect(isAdvancedRule(rule)).toBe(false);
    expect(isAdvancedRule({ ...rule, assignment_expression_version: 1, macro_assignment_expression: lit('M') })).toBe(false);
    expect(isAdvancedRule({ ...rule, macro_conditions: [{ column: 'A', op: 'eq', value: '1' }] })).toBe(true);
    expect(isAdvancedRule({ ...rule, submacro_conditions: [{ column: 'A', op: 'eq', value: '1' }] })).toBe(true);
    expect(isAdvancedRule({ ...rule, submacro_only: true })).toBe(true);
    expect(isAdvancedRule({ ...rule, submacro_category: '{dynamic: [Label]}' })).toBe(true);
  });
});
