/** A rule read back to its author: a sentence in the UI language, and its logical expression. */
import { CategorizationCondition, formatCondition, formatExpression, isExpressionCondition } from './categorization-expression';
import {
  BuilderCondition,
  BuilderGroup,
  BuilderNode,
  isListOperator,
  isNumberOperand,
  toExpression,
  treeFromConditions,
} from './rule-builder';

export type Translate = (key: string, params?: Record<string, unknown>) => string;

const K = 'CONTROLS.RULE_BUILDER.SENTENCE.';

function operandText(c: BuilderCondition, t: Translate): string {
  const column = c.column.trim() || t(`${K}NO_COLUMN`);
  return c.transform === 'none' ? column : t(`${K}TRANSFORM.${c.transform}`, { column, arg: c.transformArg });
}

function conditionText(c: BuilderCondition, t: Translate): string {
  const quoted = (value: string) => t(`${K}VALUE`, { value });
  const value = isListOperator(c.operator)
    ? c.values
        .map((v) => v.trim())
        .filter((v) => v !== '')
        .map(quoted)
        .join(', ')
    : isNumberOperand(c.transform)
      ? c.value.trim()
      : quoted(c.value);
  return t(`${K}OP.${c.operator}`, { left: operandText(c, t), value });
}

/** `nested`: a group inside another one is put between brackets. */
export function nodeText(node: BuilderNode, t: Translate, nested = false): string {
  if (node.kind === 'condition') return conditionText(node, t);
  if (node.kind === 'raw') return formatCondition(node.condition);
  const parts = node.children.map((child) => nodeText(child, t, true));
  if (parts.length === 0) return t(`${K}NOTHING`);
  if (node.mode === 'none') {
    if (parts.length === 1) return t(`${K}NOT`, { condition: parts[0] });
    const others = parts
      .slice(1)
      .map((condition) => t(`${K}NOR`, { condition }))
      .join('');
    return t(`${K}NEITHER`, { first: parts[0], others });
  }
  const text = parts.join(t(node.mode === 'all' ? `${K}AND` : `${K}OR`));
  return nested && parts.length > 1 ? `(${text})` : text;
}

export function ruleSentence(tree: BuilderGroup, macro: string, submacro: string, t: Translate): string {
  const result = submacro.trim()
    ? t(`${K}RESULT`, { macro: macro.trim(), submacro: submacro.trim() })
    : t(`${K}RESULT_MACRO`, { macro: macro.trim() });
  return t(`${K}IF`, { conditions: nodeText(tree, t), result });
}

/** The whole rule as one expression, brackets included; '' while a group is empty. */
export function ruleExpression(tree: BuilderGroup): string {
  try {
    return formatExpression(toExpression(tree));
  } catch {
    // A legacy condition the builder does not draw has no tree: the parts are written one by one.
    return tree.children
      .map((child) => {
        if (child.kind === 'raw' && !isExpressionCondition(child.condition)) return formatCondition(child.condition);
        try {
          const text = formatExpression(toExpression(child));
          return child.kind === 'group' && child.mode === 'any' && child.children.length > 1 ? `(${text})` : text;
        } catch {
          return '';
        }
      })
      .filter((text) => text !== '')
      .join(tree.mode === 'any' ? ' or ' : ' and ');
  }
}

/** The conditions of a stored rule as the builder says them, for the list; '' for a rule without conditions. */
export function conditionsText(conditions: readonly CategorizationCondition[], t: Translate): string {
  return conditions.length ? nodeText(treeFromConditions(conditions), t) : '';
}

/** The conditions of a stored rule as one logical expression; '' for a rule without conditions. */
export function conditionsExpression(conditions: readonly CategorizationCondition[]): string {
  return conditions.length ? ruleExpression(treeFromConditions(conditions)) : '';
}
