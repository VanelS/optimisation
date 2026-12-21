/**
 * Help while a mapping formula is typed: what to propose at the caret, and where a compile error is.
 * Pure text logic; the formula itself is only ever compiled by the back end.
 */

/** A function of the formula language (hermes_back `easymorph_expression._ARITIES`), with the i18n key of its help. */
export interface FormulaFunction {
  name: string;
  help: string;
}

export const FORMULA_FUNCTIONS: readonly FormulaFunction[] = [
  { name: 'if', help: 'CONTROLS.RULE_EDITOR.FN_IF' },
  { name: 'contains', help: 'CONTROLS.RULE_EDITOR.FN_CONTAINS' },
  { name: 'in', help: 'CONTROLS.RULE_EDITOR.FN_IN' },
  { name: 'isempty', help: 'CONTROLS.RULE_EDITOR.FN_ISEMPTY' },
  { name: 'left', help: 'CONTROLS.RULE_EDITOR.FN_LEFT' },
  { name: 'right', help: 'CONTROLS.RULE_EDITOR.FN_RIGHT' },
  { name: 'len', help: 'CONTROLS.RULE_EDITOR.FN_LEN' },
  { name: 'find', help: 'CONTROLS.RULE_EDITOR.FN_FIND' },
];

const KEYWORDS: readonly FormulaFunction[] = [
  { name: 'and', help: 'CONTROLS.RULE_EDITOR.KW_AND' },
  { name: 'or', help: 'CONTROLS.RULE_EDITOR.KW_OR' },
  { name: 'not', help: 'CONTROLS.RULE_EDITOR.KW_NOT' },
];

/** Words that mean something by themselves in a formula. */
const RESERVED = new Set([...FORMULA_FUNCTIONS, ...KEYWORDS].map((w) => w.name).concat(['true', 'false']));

export const MAX_SUGGESTIONS = 8;
/** A bare word shorter than this is not looked up among the columns: one letter would list most of them. */
const MIN_COLUMN_WORD = 2;

/** What is being typed at the caret: a column (inside `[`) or a word (function, keyword, or a column without brackets). */
export interface CompletionContext {
  kind: 'column' | 'word';
  /** Start of the text a suggestion replaces (the `[` for a column). */
  from: number;
  /** End of the text a suggestion replaces. */
  to: number;
  /** What was typed so far, without the bracket. */
  prefix: string;
}

export interface Suggestion {
  kind: 'column' | 'function' | 'keyword';
  label: string;
  /** Text written in place of what was typed. */
  insert: string;
  /** i18n key of a one-line help, for functions and keywords. */
  help?: string;
}

const WORD_CHAR = /[A-Za-z0-9_]/;

/** null when nothing is to be proposed at the caret: inside a text, after a closed column, or with nothing typed. */
export function completionContext(text: string, caret: number): CompletionContext | null {
  let quote = '';
  let bracket = -1;
  for (let i = 0; i < caret; i++) {
    const c = text[i];
    if (quote) {
      // Same reading as the back end: a doubled quote or a backslash keeps the text open.
      if (c === '\\') i++;
      else if (c === quote) {
        if (text[i + 1] === quote && i + 1 < caret) i++;
        else quote = '';
      }
    } else if (bracket >= 0) {
      if (c === ']') bracket = -1;
    } else if (c === "'" || c === '"') {
      quote = c;
    } else if (c === '[') {
      bracket = i;
    }
  }
  if (quote) return null;
  if (bracket >= 0) {
    const close = text.indexOf(']', caret);
    const nextOpen = text.indexOf('[', caret);
    // The caret is inside an existing `[Name]`: the whole name is replaced, not only its start.
    const inside = close >= 0 && (nextOpen < 0 || close < nextOpen) && !/['"\n]/.test(text.slice(caret, close));
    return { kind: 'column', from: bracket, to: inside ? close + 1 : caret, prefix: text.slice(bracket + 1, caret) };
  }
  let from = caret;
  while (from > 0 && WORD_CHAR.test(text[from - 1])) from--;
  const prefix = text.slice(from, caret);
  if (!prefix || !/[A-Za-z_]/.test(prefix[0])) return null;
  return { kind: 'word', from, to: caret, prefix };
}

function matchingColumns(columns: readonly string[], prefix: string, containsToo: boolean): string[] {
  const wanted = prefix.toLowerCase();
  const starts = columns.filter((c) => c.toLowerCase().startsWith(wanted));
  if (!containsToo || !wanted) return starts;
  return [...starts, ...columns.filter((c) => !c.toLowerCase().startsWith(wanted) && c.toLowerCase().includes(wanted))];
}

/** What to propose for a context, best first, at most `limit` entries. */
export function suggest(ctx: CompletionContext, columns: readonly string[], limit = MAX_SUGGESTIONS): Suggestion[] {
  const column = (name: string): Suggestion => ({ kind: 'column', label: name, insert: `[${name}]` });
  if (ctx.kind === 'column') return matchingColumns(columns, ctx.prefix, true).slice(0, limit).map(column);
  const wanted = ctx.prefix.toLowerCase();
  const functions = FORMULA_FUNCTIONS.filter((f) => f.name.startsWith(wanted)).map<Suggestion>((f) => ({
    kind: 'function',
    label: f.name,
    insert: `${f.name}(`,
    help: f.help,
  }));
  const keywords = KEYWORDS.filter((k) => k.name.startsWith(wanted) && k.name !== wanted).map<Suggestion>((k) => ({
    kind: 'keyword',
    label: k.name,
    insert: `${k.name} `,
    help: k.help,
  }));
  // A column typed without its brackets is the most common mistake: propose it with them. Not for a word that
  // is complete in the language (`or`, `in`, `len`): accepting a proposal there would rewrite what was meant.
  const complete = RESERVED.has(wanted);
  const bare = wanted.length >= MIN_COLUMN_WORD && !complete ? matchingColumns(columns, wanted, false).map(column) : [];
  return [...functions, ...keywords, ...bare].slice(0, limit);
}

/** The text with the suggestion written in place of what was typed, and where the caret goes. */
export function applySuggestion(text: string, ctx: CompletionContext, suggestion: Suggestion): { text: string; caret: number } {
  return {
    text: text.slice(0, ctx.from) + suggestion.insert + text.slice(ctx.to),
    caret: ctx.from + suggestion.insert.length,
  };
}

/** The character a compile error points at, with what surrounds it (line breaks shown as spaces). */
export function errorExcerpt(
  text: string,
  position: number,
  radius = 24,
): { before: string; at: string; after: string; end: boolean } {
  const flat = text.replace(/\s/g, ' ');
  const index = Math.max(0, Math.min(position, flat.length));
  const end = index >= flat.length;
  return {
    before: flat.slice(Math.max(0, index - radius), index),
    at: end ? '' : flat[index],
    after: end ? '' : flat.slice(index + 1, index + 1 + radius),
    end,
  };
}
