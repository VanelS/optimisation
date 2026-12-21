import { Json } from '../models';
import { formatExpression, isExpressionCondition } from '../categorization-expression';

/**
 * Stand-in for the back-end formula compiler, for the demo of the rule editor. It only recognises the shape
 * `if(condition, 'Category', [Macro_Category])` and a few common mistakes: the real compiler, its messages and
 * the sentence saying what a rule does live in hermes_back (`categorization_rule_editor.py`).
 */

type Dimension = 'macro' | 'submacro';
interface MockDiagnostic {
  dimension: Dimension;
  kind: string;
  position: number;
  message: string;
}
interface MockAssignment {
  condition: string;
  category: string;
}

const CATEGORY: Record<Dimension, string> = { macro: 'Macro_Category', submacro: 'Submacro_Category' };
const LABEL: Record<Dimension, string> = { macro: 'macro', submacro: 'sous-macro' };
const KEYWORDS = new Set(['if', 'and', 'or', 'not', 'in', 'true', 'false', 'contains', 'isempty', 'left', 'right', 'len', 'find']);

/** The formula with its texts and column names blanked, so that what is left is the formula's own syntax. */
function skeleton(text: string): { blank: string; error: Omit<MockDiagnostic, 'dimension'> | null } {
  let blank = '';
  let depth = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "'" || c === '"') {
      let end = i + 1;
      while (end < text.length && !(text[end] === c && text[end + 1] !== c)) end += text[end] === c ? 2 : 1;
      if (end >= text.length) return { blank, error: { kind: 'syntax', position: i, message: 'Texte non fermé : il manque une apostrophe.' } };
      blank += ' '.repeat(end - i + 1);
      i = end;
    } else if (c === '[') {
      const end = text.indexOf(']', i);
      if (end < 0)
        return { blank, error: { kind: 'syntax', position: i, message: "Nom de colonne non fermé ou vide : une colonne s'écrit [Colonne]." } };
      blank += ' '.repeat(end - i + 1);
      i = end;
    } else {
      if (c === '(') depth++;
      if (c === ')') depth--;
      if (depth < 0) return { blank, error: { kind: 'syntax', position: i, message: 'Texte en trop après la fin de la formule.' } };
      blank += c;
    }
  }
  if (depth > 0) return { blank, error: { kind: 'syntax', position: text.length, message: '« ) » attendu.' } };
  return { blank, error: null };
}

function compile(text: string, dimension: Dimension): { assignment?: MockAssignment; error?: MockDiagnostic } {
  const { blank, error } = skeleton(text);
  if (error) return { error: { dimension, ...error } };
  const word = /[A-Za-z_][A-Za-z_0-9]*/g;
  for (let found = word.exec(blank); found; found = word.exec(blank)) {
    if (!KEYWORDS.has(found[0].toLowerCase()))
      return {
        error: {
          dimension,
          kind: 'unsupported',
          position: found.index,
          message: `Mot inconnu : ${found[0].toLowerCase()}. Une colonne s'écrit entre crochets, un texte entre apostrophes.`,
        },
      };
  }
  const shape = /^\s*if\s*\(([\s\S]*),\s*'((?:[^']|'')*)'\s*,\s*(?:\[([^\]]+)\]|'Missing')\s*\)\s*$/i.exec(text);
  if (!shape || !/^\s*if\s*\(/i.test(text))
    return {
      error: {
        dimension,
        kind: 'unsupported',
        position: Math.max(0, text.search(/\S/)),
        message: `La formule doit être de la forme if(condition, catégorie, [${CATEGORY[dimension]}]).`,
      },
    };
  if (shape[3] && shape[3] !== CATEGORY[dimension])
    return {
      error: {
        dimension,
        kind: 'unsupported',
        position: text.lastIndexOf('['),
        message: `Dernier argument invalide : [${CATEGORY[dimension]}] ou 'Missing' attendu.`,
      },
    };
  return { assignment: { condition: shape[1].trim(), category: shape[2].replace(/''/g, "'") } };
}

/** The simplest conditions said in words; anything else stays as it is written. */
const say = (condition: string): string =>
  condition
    .replace(/not\s+contains\(\s*\[([^\]]+)\]\s*,\s*'([^']*)'\s*\)/gi, '$1 ne contient pas « $2 »')
    .replace(/contains\(\s*\[([^\]]+)\]\s*,\s*'([^']*)'\s*\)/gi, '$1 contient « $2 »')
    .replace(/\[([^\]]+)\]\s*=\s*'([^']*)'/g, '$1 vaut « $2 »')
    .replace(/\[([^\]]+)\]\s*<>\s*'([^']*)'/g, '$1 ne vaut pas « $2 »')
    .replace(/\s+and\s+/gi, ' et ')
    .replace(/\s+or\s+/gi, ' ou ');

const columnsOf = (text: string): string[] => [...text.matchAll(/\[([^\]]+)\]/g)].map((m) => m[1]);

function conditionsOf(condition: string): Json[] {
  const found: Json[] = [];
  for (const m of condition.matchAll(/\[([^\]]+)\]\s*=\s*'([^']*)'/g)) found.push({ column: m[1], op: 'eq', value: m[2] });
  for (const m of condition.matchAll(/contains\(\s*\[([^\]]+)\]\s*,\s*'([^']*)'\s*\)/gi)) found.push({ column: m[1], op: 'contains', value: m[2] });
  return found.length ? found : [{ column: columnsOf(condition)[0] ?? 'account', op: 'contains', value: '' }];
}

const blank = (formula: unknown): boolean => typeof formula !== 'string' || !formula.trim();

/** hermes_back `categorization_rule_editor.check`, approximated. */
export function mockCheckFormulas(macro: unknown, submacro: unknown, ruleId: number, enabled = true): Json {
  const none = { valid: false, rule: null, description: '', macro_category: null, submacro_category: null, submacro_computed: false, columns: [] };
  if (blank(macro) && blank(submacro))
    return { ...none, diagnostics: [{ dimension: 'macro', kind: 'missing', position: 0, message: 'Renseignez au moins une des deux formules.' }] };
  const compiled = (['macro', 'submacro'] as const).map((dimension) => {
    const text = dimension === 'macro' ? macro : submacro;
    return blank(text) ? null : { dimension, text: text as string, ...compile(text as string, dimension) };
  });
  const diagnostics = compiled.flatMap((c) => (c?.error ? [c.error] : []));
  if (diagnostics.length) return { ...none, diagnostics };
  const [m, s] = compiled.map((c) => c?.assignment ?? null);
  const parts = compiled.flatMap((c) => (c?.assignment ? [{ test: say(c.assignment.condition), what: `${LABEL[c.dimension]} « ${c.assignment.category} »` }] : []));
  const sameTest = new Set(parts.map((p) => p.test)).size === 1;
  const description = sameTest
    ? `Si ${parts[0].test} : ${parts.map((p) => p.what).join(', ')}.`
    : parts.map((p) => `${p.what[0].toUpperCase()}${p.what.slice(1)} si ${p.test}.`).join(' ');
  const columns = [...new Set(compiled.flatMap((c) => (c ? columnsOf(c.text) : [])))].filter((c) => c !== CATEGORY.macro && c !== CATEGORY.submacro);
  const rule: Json = {
    rule_id: ruleId,
    enabled,
    macro_category: m?.category ?? 'Missing',
    submacro_category: s?.category ?? 'Missing',
    conditions: conditionsOf((m ?? s)!.condition),
    // The demo keeps the text typed: it has no compiler to write the formulas back from a tree.
    mock_formulas: { macro: blank(macro) ? null : macro, submacro: blank(submacro) ? null : submacro },
  };
  if (!m) rule['submacro_only'] = true;
  if (!s) rule['macro_only'] = true;
  return {
    valid: true,
    diagnostics: [],
    rule,
    description,
    macro_category: m?.category ?? null,
    submacro_category: s?.category ?? null,
    submacro_computed: false,
    columns: columns.sort(),
  };
}

const quoted = (value: unknown): string => `'${String(value).replace(/'/g, "''")}'`;

function conditionFormula(condition: Json): string | null {
  if (isExpressionCondition(condition)) return formatExpression(condition.expression);
  const column = `[${String(condition['column'])}]`;
  const value = condition['value'];
  switch (condition['op']) {
    case 'eq':
      return `${column} = ${quoted(value)}`;
    case 'contains':
      return `contains(${column}, ${quoted(value)})`;
    case 'starts_with':
      return `left(${column}, ${String(value).length}) = ${quoted(value)}`;
    case 'in':
    case 'not_in':
      return `${condition['op'] === 'not_in' ? 'not ' : ''}in(${column}, ${quoted((value as unknown[]).join(','))}, ',')`;
    default:
      return null;
  }
}

/** hermes_back `categorization_rule_editor.open_rule`, approximated: the formulas of a stored rule. */
export function mockOpenRule(rule: Json): Json {
  const opened = { rule_id: rule['rule_id'], enabled: rule['enabled'] !== false, macro_formula: null, submacro_formula: null, description: '', editable: true, reason: null };
  const kept = rule['mock_formulas'] as { macro: string | null; submacro: string | null } | undefined;
  let macro = kept?.macro ?? null;
  let submacro = kept?.submacro ?? null;
  if (!kept) {
    const tests = ((rule['conditions'] as Json[]) ?? []).map(conditionFormula);
    const unknown = ((rule['conditions'] as Json[]) ?? []).find((_, i) => tests[i] === null);
    if (unknown) return { ...opened, editable: false, reason: `opérateur '${String(unknown['op'])}' inconnu` };
    const test = tests.length ? tests.join(' and ') : 'true';
    macro = rule['submacro_only'] ? null : `if(${test}, ${quoted(rule['macro_category'])}, [Macro_Category])`;
    submacro = rule['macro_only'] ? null : `if(${test}, ${quoted(rule['submacro_category'])}, [Submacro_Category])`;
  }
  const checked = mockCheckFormulas(macro, submacro, Number(rule['rule_id']));
  return { ...opened, macro_formula: macro, submacro_formula: submacro, description: checked['description'] };
}

/** hermes_back `assist_rule_formula`, approximated: the only fix the demo knows is closing what is left open. */
export function mockAssistFormula(dimension: Dimension, formula: string): Json {
  const none = { suggested_formula: null, warnings: [], model: 'gemini-3.0-flash' };
  const first = compile(formula, dimension).error;
  if (!first) return { status: 'formula_valid', explanation: "La formule est valide : il n'y a rien à corriger.", ...none, model: null };
  const closed = formula.trimEnd() + ')';
  if (first.message === '« ) » attendu.' && !compile(closed, dimension).error)
    return {
      status: 'suggestion_valid',
      explanation: 'Il manque une parenthèse fermante à la fin de la formule.',
      suggested_formula: closed,
      warnings: ['Validation technique uniquement : equivalence metier non garantie.'],
      model: 'gemini-3.0-flash',
    };
  return { status: 'no_suggestion', explanation: `${first.message} La démonstration ne propose pas de correction pour cette erreur.`, ...none };
}
