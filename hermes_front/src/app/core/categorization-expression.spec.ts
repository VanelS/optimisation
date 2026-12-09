import {
  ExpressionNode,
  MAX_EXPRESSION_DEPTH,
  formatCondition,
  formatExpression,
  validateCondition,
  validateExpression,
} from './categorization-expression';

const col = (value: string, position = 0): ExpressionNode => ({ type: 'column', position, value });
const lit = (value: string | number | boolean | null, position = 0): ExpressionNode => ({ type: 'literal', position, value });
const bin = (op: string, left: ExpressionNode, right: ExpressionNode): ExpressionNode => ({
  type: 'binary',
  position: 0,
  op,
  left,
  right,
});

describe('validateExpression', () => {
  it('accepts a well-formed AST', () => {
    const ast = bin(
      'and',
      bin('=', col('account'), lit('6011')),
      { type: 'call', position: 20, name: 'contains', args: [col('label'), lit('fee')] },
    );
    expect(validateExpression(ast)).toBeNull();
    expect(validateExpression({ type: 'membership', position: 0, value: col('a'), items: [lit('x'), lit('y')] })).toBeNull();
    expect(validateExpression({ type: 'unary', position: 0, op: 'not', operand: lit(true) })).toBeNull();
  });

  it('rejects unknown nodes, operators, identifiers and arities', () => {
    expect(validateExpression({ type: 'lambda', position: 0 })).toMatch(/Unsupported node type/);
    expect(validateExpression(bin('in', col('a'), lit(1)))).toMatch(/Unsupported binary operator/);
    expect(validateExpression({ type: 'identifier', position: 0, name: 'x' })).toMatch(/Unknown identifier/);
    expect(validateExpression({ type: 'call', position: 0, name: 'len', args: [] })).toMatch(/arity/);
    expect(validateExpression({ type: 'membership', position: 0, value: col('a'), items: [] })).toMatch(/IN list/);
  });

  it('rejects extra or missing fields and bad positions', () => {
    expect(validateExpression({ type: 'column', position: 0, value: 'a', extra: 1 })).toMatch(/Invalid fields/);
    expect(validateExpression({ type: 'column', value: 'a' })).toMatch(/position/);
    expect(validateExpression({ type: 'column', position: -1, value: 'a' })).toMatch(/position/);
    expect(validateExpression({ type: 'column', position: 0, value: '  ' })).toMatch(/column/);
    expect(validateExpression({ type: 'literal', position: 0, value: { a: 1 } })).toMatch(/literal/);
  });

  it('caps recursion depth', () => {
    let deep: ExpressionNode = lit(true);
    for (let i = 0; i <= MAX_EXPRESSION_DEPTH + 1; i++) deep = { type: 'unary', position: 0, op: 'not', operand: deep };
    expect(validateExpression(deep)).toMatch(/too deeply/);
    expect(formatExpression(deep)).toContain('…');
  });
});

describe('formatExpression', () => {
  it('prints columns, literals, calls and membership', () => {
    expect(formatExpression(bin('=', col('account'), lit("l'x")))).toBe("[account] = 'l''x'");
    expect(formatExpression({ type: 'call', position: 0, name: 'left', args: [col('a'), lit(2)] })).toBe('left([a], 2)');
    expect(formatExpression({ type: 'membership', position: 0, value: col('a'), items: [lit('x'), lit('y')] })).toBe(
      "[a] in ('x', 'y')",
    );
  });

  it('adds parentheses only where precedence requires them', () => {
    const orInsideAnd = bin('and', bin('or', lit(true), lit(false)), lit(true));
    expect(formatExpression(orInsideAnd)).toBe('(true or false) and true');
    expect(formatExpression(bin('or', bin('and', lit(true), lit(false)), lit(true)))).toBe('true and false or true');
    expect(formatExpression(bin('-', lit(1), bin('-', lit(2), lit(3))))).toBe('1 - (2 - 3)');
  });
});

describe('conditions', () => {
  it('validates legacy conditions', () => {
    expect(validateCondition({ column: 'account', op: 'starts_with', value: '6' })).toBeNull();
    expect(validateCondition({ column: 'account', op: 'in', value: ['6011', '6012'] })).toBeNull();
    expect(validateCondition({ column: 'account', op: 'in', value: '6011' })).toMatch(/list/);
    expect(validateCondition({ column: 'account', op: 'gt', value: 1 })).toMatch(/Unsupported operator/);
    expect(validateCondition({ column: '', op: 'eq', value: 1 })).toMatch(/column/);
  });

  it('validates expression conditions', () => {
    expect(validateCondition({ expression_version: 1, expression: col('a') })).toBeNull();
    expect(validateCondition({ expression_version: 2, expression: col('a') })).toMatch(/expression_version/);
    expect(validateCondition({ expression_version: 1, expression: { type: 'nope', position: 0 } })).toMatch(/Unsupported/);
  });

  it('formats both kinds', () => {
    expect(formatCondition({ column: 'journal', op: 'not_in', value: ['AN', 'OD'] })).toBe("[journal] not_in ('AN', 'OD')");
    expect(formatCondition({ expression_version: 1, expression: col('a') })).toBe('[a]');
  });
});
