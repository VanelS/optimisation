import {
  applySuggestion,
  completionContext,
  errorExcerpt,
  FORMULA_FUNCTIONS,
  suggest,
} from './formula-assist';

const COLUMNS = ['Entity', 'Macro_Category', 'PCI', 'PCI_Description', 'Section', 'Submacro_Category'];
/** `|` marks the caret. */
const at = (marked: string) => ({ text: marked.replace('|', ''), caret: marked.indexOf('|') });
const context = (marked: string) => {
  const { text, caret } = at(marked);
  return completionContext(text, caret);
};
const labels = (marked: string, columns = COLUMNS) => {
  const ctx = context(marked);
  return ctx ? suggest(ctx, columns).map((s) => s.label) : null;
};
const accept = (marked: string, label: string) => {
  const { text, caret } = at(marked);
  const ctx = completionContext(text, caret)!;
  const choice = suggest(ctx, COLUMNS).find((s) => s.label === label)!;
  const done = applySuggestion(text, ctx, choice);
  return `${done.text.slice(0, done.caret)}|${done.text.slice(done.caret)}`;
};

describe('completionContext', () => {
  it('proposes columns as soon as a bracket is open', () => {
    expect(context('if([|')).toEqual({ kind: 'column', from: 3, to: 4, prefix: '' });
    expect(context('if([PC|')).toEqual({ kind: 'column', from: 3, to: 6, prefix: 'PC' });
  });

  it('replaces the whole name when the caret is inside a closed column', () => {
    expect(context("if([PC|I] = '1'")).toEqual({ kind: 'column', from: 3, to: 8, prefix: 'PC' });
  });

  it('proposes functions and keywords for a word being typed', () => {
    expect(context('co|')).toEqual({ kind: 'word', from: 0, to: 2, prefix: 'co' });
    expect(context("if([PCI] = '1' an|")).toEqual({ kind: 'word', from: 15, to: 17, prefix: 'an' });
  });

  it('proposes nothing inside a text, after a closed column or with nothing typed', () => {
    expect(context("if([PCI] = 'con|")).toBeNull();
    expect(context("if([PCI] = 'it''s [co|")).toBeNull();
    expect(context('if([PCI]|')).toBeNull();
    expect(context('if(|')).toBeNull();
    expect(context('if([PCI] = 60|')).toBeNull();
  });

  it('reads a text closed before the caret as closed', () => {
    expect(context("if([PCI] = 'it''s' an|")).toEqual({ kind: 'word', from: 19, to: 21, prefix: 'an' });
    expect(context('if([PCI] = "a[b" an|')).toEqual({ kind: 'word', from: 17, to: 19, prefix: 'an' });
  });
});

describe('suggest', () => {
  it('lists the columns that start with what is typed, then those that contain it', () => {
    expect(labels('if([|')).toEqual(COLUMNS);
    expect(labels('if([pc|')).toEqual(['PCI', 'PCI_Description']);
    expect(labels('if([cat|')).toEqual(['Macro_Category', 'Submacro_Category']);
    expect(labels('if([zz|')).toEqual([]);
  });

  it('caps the list', () => {
    const many = Array.from({ length: 30 }, (_, i) => `Col_${i}`);
    expect(labels('[|', many)).toHaveLength(8);
  });

  it('lists functions, keywords, and the columns a bare word may be', () => {
    expect(labels('con|')).toEqual(['contains']);
    expect(labels('i|')).toEqual(['if', 'in', 'isempty']);
    expect(labels('an|')).toEqual(['and']);
    expect(labels('pc|')).toEqual(['PCI', 'PCI_Description']);
    expect(labels('sec|')).toEqual(['Section']);
  });

  it('does not propose a keyword that is already fully typed', () => {
    expect(labels('and|')).toEqual([]);
    expect(labels('not|')).toEqual([]);
  });

  it('does not take a complete keyword or function for the start of a column', () => {
    // Enter after `or` must stay a line break, not become [Origin].
    const columns = ['Index', 'Lender', 'Notional', 'Origin'];
    expect(labels("[A] = '1' or|", columns)).toEqual([]);
    expect(labels('not|', columns)).toEqual([]);
    expect(labels('in|', columns)).toEqual(['in']);
    expect(labels('len|', columns)).toEqual(['len']);
    expect(labels('ori|', columns)).toEqual(['Origin']);
  });

  it('knows every function of the formula language', () => {
    expect(FORMULA_FUNCTIONS.map((f) => f.name).sort()).toEqual(['contains', 'find', 'if', 'in', 'isempty', 'left', 'len', 'right']);
  });
});

describe('applySuggestion', () => {
  it('writes a column with its brackets', () => {
    expect(accept('if([pc|', 'PCI')).toBe('if([PCI]|');
    expect(accept("if([PC|I] = '1'", 'PCI_Description')).toBe("if([PCI_Description]| = '1'");
  });

  it('puts brackets around a column typed as a bare word', () => {
    expect(accept("if(pc| = '1'", 'PCI')).toBe("if([PCI]| = '1'");
  });

  it('opens the parenthesis of a function and leaves a space after a keyword', () => {
    expect(accept('con|', 'contains')).toBe('contains(|');
    expect(accept("if([PCI] = '1' an|", 'and')).toBe("if([PCI] = '1' and |");
  });
});

describe('errorExcerpt', () => {
  it('shows the character at fault with what surrounds it', () => {
    expect(errorExcerpt("if([PCI] = '601000', 'Fees')", 21, 8)).toEqual({ before: "01000', ", at: "'", after: "Fees')", end: false });
  });

  it('marks the end of the formula when the problem is a missing end', () => {
    expect(errorExcerpt("if([PCI]='601000','Fees'", 24, 6)).toEqual({ before: "'Fees'", at: '', after: '', end: true });
  });

  it('reads a formula written on several lines as one line', () => {
    expect(errorExcerpt("if(\n  [PCI] = '1',\n  x)", 21, 6)).toEqual({ before: "1',   ", at: 'x', after: ')', end: false });
  });

  it('never fails on a position outside the text', () => {
    expect(errorExcerpt('if(', 99, 6)).toEqual({ before: 'if(', at: '', after: '', end: true });
    expect(errorExcerpt('', 0, 6)).toEqual({ before: '', at: '', after: '', end: true });
  });
});
