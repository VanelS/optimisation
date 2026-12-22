import { describe, expect, it } from 'vitest';
import { BuilderCondition, BuilderGroup, BuilderNode, newCondition } from './rule-builder';
import { CategorizationCondition, ExpressionNode } from './categorization-expression';
import { Translate, conditionsExpression, conditionsText, ruleExpression, ruleSentence } from './rule-sentence';

/** The French strings of `public/i18n/fr/controls.json` (CONTROLS.RULE_BUILDER.SENTENCE). */
const FR: Record<string, string> = {
  IF: 'Si {{conditions}}, alors {{result}}.',
  AND: ' et ',
  OR: ' ou ',
  NEITHER: 'ni {{first}}{{others}}',
  NOR: ' ni {{condition}}',
  NOT: 'pas ({{condition}})',
  NOTHING: '…',
  NO_COLUMN: '…',
  VALUE: '« {{value}} »',
  RESULT: 'macro {{macro}}, sous-macro {{submacro}}',
  RESULT_MACRO: 'macro {{macro}}, sans sous-macro (règle de passe 2)',
  'TRANSFORM.left': '{{column}} ({{arg}} premiers caractères)',
  'TRANSFORM.right': '{{column}} ({{arg}} derniers caractères)',
  'TRANSFORM.len': '{{column}} (longueur)',
  'TRANSFORM.find': '{{column}} (position de « {{arg}} »)',
  'OP.eq': '{{left}} est égal à {{value}}',
  'OP.neq': '{{left}} est différent de {{value}}',
  'OP.contains': '{{left}} contient {{value}}',
  'OP.not_contains': '{{left}} ne contient pas {{value}}',
  'OP.starts_with': '{{left}} commence par {{value}}',
  'OP.not_starts_with': '{{left}} ne commence pas par {{value}}',
  'OP.empty': '{{left}} est vide',
  'OP.not_empty': '{{left}} n’est pas vide',
  'OP.in': '{{left}} fait partie de {{value}}',
  'OP.not_in': '{{left}} ne fait pas partie de {{value}}',
  'OP.gt': '{{left}} est supérieur à {{value}}',
  'OP.gte': '{{left}} est supérieur ou égal à {{value}}',
  'OP.lt': '{{left}} est inférieur à {{value}}',
  'OP.lte': '{{left}} est inférieur ou égal à {{value}}',
};
const t: Translate = (key, params = {}) =>
  (FR[key.replace('CONTROLS.RULE_BUILDER.SENTENCE.', '')] ?? key).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(params[name] ?? ''));

const cond = (patch: Partial<BuilderCondition>): BuilderCondition => ({ ...newCondition(), ...patch });
const group = (mode: BuilderGroup['mode'], ...children: BuilderNode[]): BuilderGroup => ({ kind: 'group', mode, children });

const EXAMPLE = group(
  'all',
  cond({ column: 'Journal', operator: 'eq', value: 'POOL' }),
  cond({ column: 'Label', operator: 'contains', value: 'CASH' }),
  group('any', cond({ column: 'PCI', operator: 'starts_with', value: '512' }), cond({ column: 'Label', transform: 'len', operator: 'gt', value: '3' })),
);

describe('rule sentence', () => {
  it('reads a rule back as a sentence, groups between brackets', () => {
    expect(ruleSentence(EXAMPLE, 'CRS', 'Cash pooling', t)).toBe(
      'Si Journal est égal à « POOL » et Label contient « CASH » et (PCI commence par « 512 » ou Label (longueur) est supérieur à 3), alors macro CRS, sous-macro Cash pooling.',
    );
  });

  it('says a rule without a sub-macro is a rule of the second pass', () => {
    const tree = group('all', cond({ column: 'Entity', operator: 'in', values: ['NX000', 'NX001'] }));
    expect(ruleSentence(tree, 'Valuation', '', t)).toBe(
      'Si Entity fait partie de « NX000 », « NX001 », alors macro Valuation, sans sous-macro (règle de passe 2).',
    );
  });

  it('says "neither … nor" for a group where no condition may hold', () => {
    const tree = group('none', cond({ column: 'Isin', operator: 'empty' }), cond({ column: 'PCI', transform: 'left', transformArg: '2', operator: 'eq', value: '60' }));
    expect(ruleSentence(tree, 'M', 'S', t)).toBe('Si ni Isin est vide ni PCI (2 premiers caractères) est égal à « 60 », alors macro M, sous-macro S.');
    expect(ruleSentence(group('none', cond({ column: 'Isin', operator: 'empty' })), 'M', 'S', t)).toBe('Si pas (Isin est vide), alors macro M, sous-macro S.');
  });
});

describe('rule expression', () => {
  it('writes the whole rule with its brackets', () => {
    expect(ruleExpression(EXAMPLE)).toBe("[Journal] = 'POOL' and contains([Label], 'CASH') and (left([PCI], 3) = '512' or len([Label]) > 3)");
    expect(ruleExpression(group('none', cond({ column: 'A', operator: 'eq', value: '1' }), cond({ column: 'B', operator: 'not_in', values: ['x'] })))).toBe(
      "not ([A] = '1' or not [B] in ('x'))",
    );
  });

  it('is empty while a group is empty, and still written when a condition is not drawn', () => {
    expect(ruleExpression(group('all'))).toBe('');
    const tree = group('all', { kind: 'raw', condition: { column: 'A', op: 'between', value: '1' } }, cond({ column: 'B', operator: 'empty' }));
    expect(ruleExpression(tree)).toBe("[A] between '1' and isempty([B])");
  });
});

describe('the conditions of a stored rule, for the list', () => {
  const lit = (value: string | number): ExpressionNode => ({ type: 'literal', position: 0, value });
  const col = (value: string): ExpressionNode => ({ type: 'column', position: 0, value });
  const call = (name: string, ...args: ExpressionNode[]): ExpressionNode => ({ type: 'call', position: 0, name, args });
  const binary = (op: string, left: ExpressionNode, right: ExpressionNode): ExpressionNode => ({ type: 'binary', position: 0, op, left, right });
  // journal is POOL and (account starts with 512 or the label is longer than 3)
  const STORED: CategorizationCondition[] = [
    { column: 'journal', op: 'eq', value: 'POOL' },
    {
      expression_version: 1,
      expression: binary('or', binary('=', call('left', col('account'), lit(3)), lit('512')), binary('>', call('len', col('label')), lit(3))),
    },
  ];

  it('says them as the builder does, operators and logic included', () => {
    expect(conditionsText(STORED, t)).toBe('journal est égal à « POOL » et (account commence par « 512 » ou label (longueur) est supérieur à 3)');
    expect(conditionsText([{ column: 'journal', op: 'not_in', value: ['A', 'B'] }], t)).toBe('journal ne fait pas partie de « A », « B »');
  });

  it('writes them as one logical expression, brackets included', () => {
    expect(conditionsExpression(STORED)).toBe("[journal] = 'POOL' and (left([account], 3) = '512' or len([label]) > 3)");
  });

  it('keeps as it is written a condition the builder does not draw', () => {
    const twoColumns: CategorizationCondition[] = [{ expression_version: 1, expression: binary('=', col('debit'), col('credit')) }];
    expect(conditionsText(twoColumns, t)).toBe('[debit] = [credit]');
  });

  it('has nothing to say about a rule without conditions', () => {
    expect(conditionsText([], t)).toBe('');
    expect(conditionsExpression([])).toBe('');
  });
});
