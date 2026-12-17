/**
 * The accounting entry in the analysis panel. The processed file names its columns differently from one
 * extraction to the next (`Accounting_Event_Code`, `ACCOUNTING_EVENT_CODE`…), so names are compared folded.
 */
export interface EntryField {
  name: string;
  value: unknown;
  /** Shown first, the rest sits behind « every column ». */
  main: boolean;
}

const fold = (name: string) => name.toLowerCase().replace(/[^a-z0-9€]/g, '');

/** What a controller reads to judge a category, in reading order. */
const MAIN = [
  'key',
  'documentnb',
  'entity',
  'amountbaseccym€',
  'netamountbaseccy',
  'amount',
  'baseccy',
  'transactionccy',
  'pci',
  'account',
  'pcidescription',
  'accountingeventcode',
  'accountingentrycomment',
  'accountingdate',
  'postingdate',
  'ledgergroup',
  'activity',
  'desk',
  'section',
  'operatorname',
].map(fold);

/** Technical columns that say nothing about the entry. */
const HIDDEN = /^(_|row_uid$|identity_key$|input_source_)/i;

export function entryFields(values: Record<string, unknown> | null | undefined): EntryField[] {
  if (!values) return [];
  const entries = Object.entries(values).filter(([name]) => !HIDDEN.test(name));
  const rank = (name: string) => {
    const i = MAIN.indexOf(fold(name));
    return i < 0 ? Number.MAX_SAFE_INTEGER : i;
  };
  const main = entries
    .filter(([name]) => rank(name) !== Number.MAX_SAFE_INTEGER)
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([name, value]) => ({ name, value, main: true }));
  const others = entries
    .filter(([name]) => rank(name) === Number.MAX_SAFE_INTEGER)
    .map(([name, value]) => ({ name, value, main: false }));
  return [...main, ...others];
}
