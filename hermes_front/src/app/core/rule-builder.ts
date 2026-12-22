/**
 * Rule builder: the conditions of a categorization rule as a tree of plain conditions and groups, and its
 * round trip with what the back end stores (`conditions`: legacy `{column, op, value}` or expression AST v1).
 *
 * Columns are read as text by the pipeline and the expression engine converts nothing: a text is compared with a
 * text, a number with a number. So ordered comparisons are only offered where the operand is a number (length,
 * position); everywhere else the builder compares texts.
 */
import {
  CategorizationCondition,
  CategorizationRule,
  ExpressionNode,
  LegacyCondition,
  isExpressionCondition,
} from './categorization-expression';

export type GroupMode = 'all' | 'any' | 'none';
export type Operator =
  | 'eq'
  | 'neq'
  | 'contains'
  | 'not_contains'
  | 'starts_with'
  | 'not_starts_with'
  | 'empty'
  | 'not_empty'
  | 'in'
  | 'not_in'
  | 'gt'
  | 'gte'
  | 'lt'
  | 'lte';
export type Transform = 'none' | 'left' | 'right' | 'len' | 'find';

export interface BuilderCondition {
  kind: 'condition';
  column: string;
  transform: Transform;
  /** `left` / `right`: how many characters; `find`: the text looked for. */
  transformArg: string;
  operator: Operator;
  value: string;
  /** Values of `in` / `not_in`. */
  values: string[];
}

export interface BuilderGroup {
  kind: 'group';
  mode: GroupMode;
  children: BuilderNode[];
}

/** A condition the builder does not draw (two columns compared, a calculation…): kept as it is, edited as JSON. */
export interface BuilderRaw {
  kind: 'raw';
  condition: CategorizationCondition;
}

export type BuilderNode = BuilderCondition | BuilderGroup | BuilderRaw;

export const TRANSFORMS: readonly Transform[] = ['none', 'left', 'right', 'len', 'find'];
export const TEXT_OPERATORS: readonly Operator[] = [
  'eq',
  'neq',
  'contains',
  'not_contains',
  'starts_with',
  'not_starts_with',
  'in',
  'not_in',
  'empty',
  'not_empty',
];
export const NUMBER_OPERATORS: readonly Operator[] = ['eq', 'neq', 'gt', 'gte', 'lt', 'lte'];
/** Category the pipeline gives when no rule decides; a rule of the second pass stores it as its sub-macro. */
export const MISSING_CATEGORY = 'Missing';
export const MAX_GROUP_DEPTH = 12;

const COMPARISONS: Record<string, Operator> = { '=': 'eq', '<>': 'neq', '!=': 'neq', '>': 'gt', '>=': 'gte', '<': 'lt', '<=': 'lte' };
const BINARY_OF: Partial<Record<Operator, string>> = { eq: '=', neq: '<>', gt: '>', gte: '>=', lt: '<', lte: '<=' };
const NEGATION: Partial<Record<Operator, Operator>> = {
  eq: 'neq',
  contains: 'not_contains',
  starts_with: 'not_starts_with',
  empty: 'not_empty',
  in: 'not_in',
};
/** Operators a legacy condition can carry; `empty` / `not_empty` are written `eq ""` / `neq ""`. */
const LEGACY_SAFE: readonly Operator[] = ['eq', 'neq', 'contains', 'starts_with', 'in', 'not_in', 'empty', 'not_empty'];

export const isNumberOperand = (transform: Transform): boolean => transform === 'len' || transform === 'find';
export const operatorsFor = (transform: Transform): readonly Operator[] => (isNumberOperand(transform) ? NUMBER_OPERATORS : TEXT_OPERATORS);
export const needsValue = (operator: Operator): boolean => operator !== 'empty' && operator !== 'not_empty';
export const isListOperator = (operator: Operator): boolean => operator === 'in' || operator === 'not_in';

export function newCondition(): BuilderCondition {
  return { kind: 'condition', column: '', transform: 'none', transformArg: '', operator: 'eq', value: '', values: [] };
}

export function newGroup(mode: GroupMode = 'any'): BuilderGroup {
  return { kind: 'group', mode, children: [newCondition()] };
}

/** Smallest positive number no rule uses: a deleted rule leaves its number to the next one. */
export function smallestFreeId(rules: readonly { rule_id: number }[]): number {
  const used = new Set(rules.map((r) => r.rule_id));
  let id = 1;
  while (used.has(id)) id++;
  return id;
}

/**
 * True when `conditions` alone do not say what the rule does: conditions of its own for the macro or the
 * sub-macro, a rule that only gives the sub-macro, or a calculated sub-macro. Such a rule comes from the import;
 * the builder shows it and leaves its edition to the JSON.
 */
export function isAdvancedRule(rule: CategorizationRule): boolean {
  return (
    !!rule.macro_conditions?.length ||
    !!rule.submacro_conditions?.length ||
    rule.submacro_only === true ||
    rule.submacro_category.startsWith('{')
  );
}

/**
 * The rule the builder saves: its conditions decide alone. The trees of the formulas an imported rule came with are
 * dropped on purpose, the engine would evaluate them and ignore the new conditions.
 */
export function builtRule(fields: {
  rule_id: number;
  enabled: boolean;
  macro: string;
  submacro: string;
  conditions: CategorizationCondition[];
}): CategorizationRule {
  const submacro = fields.submacro.trim();
  return {
    rule_id: fields.rule_id,
    enabled: fields.enabled,
    macro_category: fields.macro.trim(),
    submacro_category: submacro || MISSING_CATEGORY,
    conditions: fields.conditions,
    ...(submacro ? {} : { macro_only: true }),
  };
}

/** Sub-macro as the builder shows it: empty for a rule of the second pass. */
export function shownSubmacro(rule: CategorizationRule): string {
  return rule.macro_only ? '' : rule.submacro_category;
}

// ---- stored conditions -> tree ----

export function treeFromConditions(conditions: readonly CategorizationCondition[]): BuilderGroup {
  const root: BuilderGroup = { kind: 'group', mode: 'all', children: [] };
  for (const condition of conditions) {
    const node = isExpressionCondition(condition) ? fromExpression(condition.expression, condition) : fromLegacy(condition);
    if (node.kind === 'group' && node.mode === 'all') root.children.push(...node.children);
    else root.children.push(node);
  }
  // A rule that is one "at least one" or "none" group is shown as that group, not as a group inside a group.
  const only = root.children.length === 1 ? root.children[0] : null;
  return only?.kind === 'group' ? only : root;
}

function fromLegacy(condition: LegacyCondition): BuilderNode {
  const { column, op, value } = condition;
  const base = { ...newCondition(), column: String(column ?? '') };
  if ((op === 'in' || op === 'not_in') && Array.isArray(value)) return { ...base, operator: op, values: value.map((v) => String(v)) };
  if (Array.isArray(value)) return { kind: 'raw', condition };
  const text = value === null || value === undefined ? '' : String(value);
  if ((op === 'eq' || op === 'neq') && text === '') return { ...base, operator: op === 'eq' ? 'empty' : 'not_empty' };
  if (op === 'eq' || op === 'neq' || op === 'contains' || op === 'starts_with') return { ...base, operator: op, value: text };
  return { kind: 'raw', condition };
}

type Operand = Pick<BuilderCondition, 'column' | 'transform' | 'transformArg'>;

function operandOf(node: ExpressionNode): Operand | null {
  if (node.type === 'column') return { column: node.value, transform: 'none', transformArg: '' };
  if (node.type !== 'call' || node.args[0]?.type !== 'column') return null;
  const column = node.args[0].value;
  const arg = node.args[1];
  if (node.name === 'len' && node.args.length === 1) return { column, transform: 'len', transformArg: '' };
  if ((node.name === 'left' || node.name === 'right') && arg?.type === 'literal' && Number.isInteger(arg.value) && (arg.value as number) >= 0) {
    return { column, transform: node.name, transformArg: String(arg.value) };
  }
  if (node.name === 'find' && arg?.type === 'literal' && typeof arg.value === 'string') {
    return { column, transform: 'find', transformArg: arg.value };
  }
  return null;
}

function chain(node: ExpressionNode, op: 'and' | 'or'): ExpressionNode[] {
  return node.type === 'binary' && node.op === op ? [...chain(node.left, op), ...chain(node.right, op)] : [node];
}

const rawOf = (expression: ExpressionNode, source?: CategorizationCondition): BuilderRaw => ({
  kind: 'raw',
  condition: source ?? { expression_version: 1, expression },
});

/** `source`: the stored condition `node` is the whole of, kept untouched when the builder cannot draw it. */
function fromExpression(node: ExpressionNode, source?: CategorizationCondition): BuilderNode {
  if (node.type === 'binary' && (node.op === 'and' || node.op === 'or')) {
    const children = chain(node, node.op).flatMap((part) => {
      const child = fromExpression(part);
      return child.kind === 'group' && child.mode === 'all' && node.op === 'and' ? child.children : [child];
    });
    return { kind: 'group', mode: node.op === 'and' ? 'all' : 'any', children };
  }
  if (node.type === 'unary' && node.op === 'not') {
    const inner = fromExpression(node.operand);
    if (inner.kind === 'group' && inner.mode === 'any') return { ...inner, mode: 'none' };
    if (inner.kind === 'condition' && NEGATION[inner.operator]) return { ...inner, operator: NEGATION[inner.operator]! };
    if (inner.kind === 'raw') return rawOf(node, source);
    return { kind: 'group', mode: 'none', children: [inner] };
  }
  return simpleCondition(node) ?? rawOf(node, source);
}

function simpleCondition(node: ExpressionNode): BuilderCondition | null {
  if (node.type === 'binary' && node.op in COMPARISONS && node.right.type === 'literal') {
    const operand = operandOf(node.left);
    const operator = COMPARISONS[node.op];
    const value = node.right.value;
    if (!operand) return null;
    if (isNumberOperand(operand.transform)) {
      return typeof value === 'number' ? { ...newCondition(), ...operand, operator, value: String(value) } : null;
    }
    if (typeof value !== 'string' || (operator !== 'eq' && operator !== 'neq')) return null;
    // `left([c], 3) = 'abc'` is how "starts with abc" is written; shown as such when the lengths agree.
    if (operand.transform === 'left' && Number(operand.transformArg) === value.length && value.length > 0) {
      return { ...newCondition(), column: operand.column, operator: operator === 'eq' ? 'starts_with' : 'not_starts_with', value };
    }
    if (value === '') return { ...newCondition(), ...operand, operator: operator === 'eq' ? 'empty' : 'not_empty' };
    return { ...newCondition(), ...operand, operator, value };
  }
  if (node.type === 'membership') {
    const operand = operandOf(node.value);
    if (!operand || isNumberOperand(operand.transform)) return null;
    if (!node.items.every((item) => item.type === 'literal' && typeof item.value === 'string')) return null;
    const values = node.items.map((item) => (item as { value: string }).value);
    return { ...newCondition(), ...operand, operator: 'in', values };
  }
  if (node.type !== 'call') return null;
  const operand = node.args[0] ? operandOf(node.args[0]) : null;
  if (!operand || isNumberOperand(operand.transform)) return null;
  const [, second, third] = node.args;
  if (node.name === 'isempty') return { ...newCondition(), ...operand, operator: 'empty' };
  if (node.name === 'contains' && second?.type === 'literal' && typeof second.value === 'string') {
    return { ...newCondition(), ...operand, operator: 'contains', value: second.value };
  }
  if (
    node.name === 'in' &&
    second?.type === 'literal' &&
    typeof second.value === 'string' &&
    third?.type === 'literal' &&
    typeof third.value === 'string' &&
    third.value !== ''
  ) {
    // The engine trims each entry of the delimited list.
    return { ...newCondition(), ...operand, operator: 'in', values: second.value.split(third.value).map((entry) => entry.trim()) };
  }
  return null;
}

// ---- tree -> stored conditions ----

export function conditionsFromTree(root: BuilderGroup): CategorizationCondition[] {
  if (root.mode !== 'all') return [{ expression_version: 1, expression: toExpression(root) }];
  return root.children.map((child) => {
    if (child.kind === 'raw') return child.condition;
    return (child.kind === 'condition' ? asLegacy(child) : null) ?? { expression_version: 1, expression: toExpression(child) };
  });
}

function asLegacy(c: BuilderCondition): LegacyCondition | null {
  if (c.transform !== 'none' || !LEGACY_SAFE.includes(c.operator)) return null;
  if (c.operator === 'empty') return { column: c.column.trim(), op: 'eq', value: '' };
  if (c.operator === 'not_empty') return { column: c.column.trim(), op: 'neq', value: '' };
  return { column: c.column.trim(), op: c.operator, value: isListOperator(c.operator) ? cleanValues(c.values) : c.value };
}

const cleanValues = (values: readonly string[]): string[] => values.map((v) => v.trim()).filter((v) => v !== '');
const lit = (value: string | number): ExpressionNode => ({ type: 'literal', position: 0, value });
const call = (name: string, ...args: ExpressionNode[]): ExpressionNode => ({ type: 'call', position: 0, name, args });
const not = (operand: ExpressionNode): ExpressionNode => ({ type: 'unary', position: 0, op: 'not', operand });
const binary = (op: string, left: ExpressionNode, right: ExpressionNode): ExpressionNode => ({ type: 'binary', position: 0, op, left, right });

function operandExpression(c: BuilderCondition): ExpressionNode {
  const column: ExpressionNode = { type: 'column', position: 0, value: c.column.trim() };
  switch (c.transform) {
    case 'left':
    case 'right':
      return call(c.transform, column, lit(Number(c.transformArg)));
    case 'len':
      return call('len', column);
    case 'find':
      return call('find', column, lit(c.transformArg));
    default:
      return column;
  }
}

function conditionExpression(c: BuilderCondition): ExpressionNode {
  const operand = operandExpression(c);
  const value = isNumberOperand(c.transform) ? Number(c.value) : c.value;
  switch (c.operator) {
    case 'contains':
      return call('contains', operand, lit(c.value));
    case 'not_contains':
      return not(call('contains', operand, lit(c.value)));
    case 'starts_with':
      return binary('=', call('left', operand, lit(c.value.length)), lit(c.value));
    case 'not_starts_with':
      return binary('<>', call('left', operand, lit(c.value.length)), lit(c.value));
    case 'empty':
      return call('isempty', operand);
    case 'not_empty':
      return not(call('isempty', operand));
    case 'in':
    case 'not_in': {
      const membership: ExpressionNode = { type: 'membership', position: 0, value: operand, items: cleanValues(c.values).map(lit) };
      return c.operator === 'in' ? membership : not(membership);
    }
    default:
      return binary(BINARY_OF[c.operator] ?? '=', operand, lit(value));
  }
}

/** Expression of a node; throws on an empty group and on a legacy condition the builder cannot draw. */
export function toExpression(node: BuilderNode): ExpressionNode {
  if (node.kind === 'condition') return conditionExpression(node);
  if (node.kind === 'raw') {
    if (isExpressionCondition(node.condition)) return node.condition.expression;
    throw new Error('A legacy condition the builder cannot draw only stands at the top of a rule');
  }
  if (node.children.length === 0) throw new Error('An empty group has no expression');
  const parts = node.children.map(toExpression);
  const joined = parts.reduce((left, right) => binary(node.mode === 'all' ? 'and' : 'or', left, right));
  return node.mode === 'none' ? not(joined) : joined;
}

// ---- validation ----

/** i18n key of the first thing that keeps the tree from being saved, or null. */
export function treeProblem(root: BuilderGroup, depth = 0): string | null {
  if (depth > MAX_GROUP_DEPTH) return 'CONTROLS.RULE_BUILDER.ERR_DEPTH';
  if (root.children.length === 0) return depth === 0 ? 'CONTROLS.RULE_BUILDER.ERR_EMPTY' : 'CONTROLS.RULE_BUILDER.ERR_GROUP';
  for (const child of root.children) {
    const problem = child.kind === 'group' ? treeProblem(child, depth + 1) : child.kind === 'condition' ? conditionProblem(child) : null;
    if (problem) return problem;
  }
  return null;
}

export function conditionProblem(c: BuilderCondition): string | null {
  if (!c.column.trim()) return 'CONTROLS.RULE_BUILDER.ERR_COLUMN';
  if ((c.transform === 'left' || c.transform === 'right') && !/^\d+$/.test(c.transformArg.trim())) return 'CONTROLS.RULE_BUILDER.ERR_COUNT';
  if (c.transform === 'find' && c.transformArg === '') return 'CONTROLS.RULE_BUILDER.ERR_FIND';
  if (!operatorsFor(c.transform).includes(c.operator)) return 'CONTROLS.RULE_BUILDER.ERR_OPERATOR';
  if (isListOperator(c.operator)) return cleanValues(c.values).length ? null : 'CONTROLS.RULE_BUILDER.ERR_LIST';
  if (!needsValue(c.operator)) return null;
  if (isNumberOperand(c.transform)) return /^-?\d+(\.\d+)?$/.test(c.value.trim()) ? null : 'CONTROLS.RULE_BUILDER.ERR_NUMBER';
  return c.value === '' ? 'CONTROLS.RULE_BUILDER.ERR_VALUE' : null;
}
