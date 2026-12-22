/**
 * Categorization rules (inline in `data_transformation.params.categorization_rules`) and the
 * versioned expression AST of hermes_back `easymorph_expression.py`. Validation mirrors the
 * back end's structural checks so an invalid rule is caught before a version is created.
 */

export type ExpressionScalar = string | number | boolean | null;

export type ExpressionNode =
  | { type: 'literal'; position: number; value: ExpressionScalar }
  | { type: 'column'; position: number; value: string }
  | { type: 'identifier'; position: number; name: string }
  | { type: 'unary'; position: number; op: '+' | '-' | 'not'; operand: ExpressionNode }
  | { type: 'binary'; position: number; op: string; left: ExpressionNode; right: ExpressionNode }
  | { type: 'membership'; position: number; value: ExpressionNode; items: ExpressionNode[] }
  | { type: 'call'; position: number; name: string; args: ExpressionNode[] };

export interface LegacyCondition {
  column: string;
  op: string;
  value: unknown;
}

export interface ExpressionCondition {
  expression_version: 1;
  expression: ExpressionNode;
}

export type CategorizationCondition = LegacyCondition | ExpressionCondition;

export interface CategorizationRule {
  rule_id: number;
  enabled?: boolean;
  macro_category: string;
  submacro_category: string;
  conditions: CategorizationCondition[];
  macro_conditions?: CategorizationCondition[];
  submacro_conditions?: CategorizationCondition[];
  macro_only?: boolean;
  submacro_only?: boolean;
  assignment_expression_version?: 1 | null;
  macro_assignment_expression?: ExpressionNode | null;
  submacro_assignment_expression?: ExpressionNode | null;
}

/** Front-end recursion guard (the back end caps depth at 64 and node count at 4096). */
export const MAX_EXPRESSION_DEPTH = 100;

/** Same list as `_evaluate_condition` of the back end. */
export const LEGACY_OPERATORS = ['eq', 'neq', 'in', 'not_in', 'contains', 'starts_with'] as const;

const PRECEDENCE: Record<string, number> = {
  or: 10,
  and: 20,
  '=': 40,
  '<>': 40,
  '!=': 40,
  '>': 40,
  '>=': 40,
  '<': 40,
  '<=': 40,
  '&': 50,
  '+': 60,
  '-': 60,
  '*': 70,
  '/': 70,
};
const MEMBERSHIP_PRECEDENCE = 40;
const ARITIES: Record<string, number> = { if: 3, contains: 2, in: 3, isempty: 1, left: 2, right: 2, len: 1, find: 2 };
const FIELDS: Record<string, string[]> = {
  literal: ['value'],
  column: ['value'],
  identifier: ['name'],
  unary: ['op', 'operand'],
  binary: ['op', 'left', 'right'],
  membership: ['value', 'items'],
  call: ['name', 'args'],
};

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const isScalar = (v: unknown) =>
  v === null || typeof v === 'string' || typeof v === 'boolean' || (typeof v === 'number' && Number.isFinite(v));

/** null when the AST is structurally valid, otherwise the first problem found. */
export function validateExpression(node: unknown, depth = 0): string | null {
  if (depth > MAX_EXPRESSION_DEPTH) return 'Expression is nested too deeply';
  if (!isObject(node)) return 'Each expression node must be an object';
  const type = node['type'];
  if (typeof type !== 'string' || !(type in FIELDS)) return `Unsupported node type: ${String(type)}`;
  const position = node['position'];
  if (typeof position !== 'number' || !Number.isInteger(position) || position < 0) return 'Invalid node position';
  const expected = new Set(['type', 'position', ...FIELDS[type]]);
  const keys = Object.keys(node);
  if (keys.length !== expected.size || keys.some((k) => !expected.has(k))) return `Invalid fields on ${type} node`;

  switch (type) {
    case 'literal':
      return isScalar(node['value']) ? null : 'Unsupported literal value';
    case 'column': {
      const v = node['value'];
      return typeof v === 'string' && v.trim() ? null : 'Invalid column reference';
    }
    case 'identifier':
      return `Unknown identifier: ${String(node['name'])}`;
    case 'unary':
      if (!['+', '-', 'not'].includes(node['op'] as string)) return 'Unsupported unary operator';
      return validateExpression(node['operand'], depth + 1);
    case 'binary': {
      const op = node['op'];
      if (typeof op !== 'string' || !(op in PRECEDENCE)) return `Unsupported binary operator: ${String(op)}`;
      return validateExpression(node['left'], depth + 1) ?? validateExpression(node['right'], depth + 1);
    }
    case 'membership': {
      const items = node['items'];
      if (!Array.isArray(items) || items.length === 0) return 'Invalid IN list';
      return validateExpression(node['value'], depth + 1) ?? firstError(items, depth + 1);
    }
    default: {
      const name = node['name'];
      const args = node['args'];
      if (typeof name !== 'string' || !Array.isArray(args)) return 'Invalid function call';
      if (ARITIES[name] !== args.length) return `Unknown function or invalid arity: ${name}`;
      return firstError(args, depth + 1);
    }
  }
}

function firstError(nodes: unknown[], depth: number): string | null {
  for (const n of nodes) {
    const error = validateExpression(n, depth);
    if (error) return error;
  }
  return null;
}

const quote = (s: string) => `'${s.replace(/\\/g, '\\\\').replace(/'/g, "''")}'`;
const literal = (v: unknown) => (typeof v === 'string' ? quote(v) : String(v));

/** Readable EasyMorph-like text, e.g. `[account] = '6011' and contains([label], 'fee')`. */
export function formatExpression(node: unknown, depth = 0): string {
  if (depth > MAX_EXPRESSION_DEPTH) return '…';
  if (!isObject(node)) return '?';
  const n = node as ExpressionNode;
  const sub = (child: ExpressionNode, parentPrec: number, strict = false) => {
    const text = formatExpression(child, depth + 1);
    const prec = precedenceOf(child);
    return prec !== null && (prec < parentPrec || (strict && prec === parentPrec)) ? `(${text})` : text;
  };
  switch (n.type) {
    case 'literal':
      return literal(n.value);
    case 'column':
      return `[${n.value}]`;
    case 'identifier':
      return n.name;
    case 'unary':
      return n.op === 'not' ? `not ${sub(n.operand, 30)}` : `${n.op}${sub(n.operand, 80)}`;
    case 'binary': {
      const prec = PRECEDENCE[n.op] ?? 0;
      return `${sub(n.left, prec)} ${n.op} ${sub(n.right, prec, true)}`;
    }
    case 'membership':
      return `${sub(n.value, MEMBERSHIP_PRECEDENCE + 1)} in (${(n.items ?? []).map((i) => formatExpression(i, depth + 1)).join(', ')})`;
    case 'call':
      return `${n.name}(${(n.args ?? []).map((a) => formatExpression(a, depth + 1)).join(', ')})`;
    default:
      return '?';
  }
}

function precedenceOf(node: ExpressionNode): number | null {
  if (!isObject(node)) return null;
  if (node.type === 'binary') return PRECEDENCE[node.op] ?? 0;
  if (node.type === 'membership') return MEMBERSHIP_PRECEDENCE;
  if (node.type === 'unary' && node.op === 'not') return 30;
  return null;
}

export const isExpressionCondition = (c: unknown): c is ExpressionCondition =>
  isObject(c) && 'expression_version' in c;

/** null when the condition is valid (legacy `{column, op, value}` or versioned expression). */
export function validateCondition(c: unknown): string | null {
  if (!isObject(c)) return 'Each condition must be an object';
  if (isExpressionCondition(c)) {
    if (c.expression_version !== 1) return 'expression_version must be 1';
    const keys = Object.keys(c);
    if (keys.length !== 2 || !('expression' in c)) return 'An expression condition has exactly expression_version and expression';
    return validateExpression(c.expression);
  }
  const keys = Object.keys(c);
  if (keys.length !== 3 || !['column', 'op', 'value'].every((k) => k in c)) return 'A condition has exactly column, op and value';
  if (typeof c['column'] !== 'string' || !c['column'].trim()) return 'Condition column is required';
  if (!(LEGACY_OPERATORS as readonly string[]).includes(c['op'] as string)) return `Unsupported operator: ${String(c['op'])}`;
  const listOp = c['op'] === 'in' || c['op'] === 'not_in';
  if (listOp !== Array.isArray(c['value'])) return listOp ? 'in / not_in expect a list value' : 'This operator expects a single value';
  return null;
}

/** `[account] starts_with '6'` or the formatted expression. */
export function formatCondition(c: CategorizationCondition): string {
  if (isExpressionCondition(c)) return formatExpression(c.expression);
  const value = Array.isArray(c.value) ? `(${c.value.map(literal).join(', ')})` : literal(c.value);
  return `[${c.column}] ${c.op} ${value}`;
}
