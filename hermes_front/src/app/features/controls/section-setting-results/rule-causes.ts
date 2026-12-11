/**
 * The back end explains a failed rule with a technical English message, stored with the run.
 * Each known message maps to a cause that has a business sentence (`PLANNING.SS.CAUSE.*`).
 */
const CAUSES: readonly (readonly [RegExp, string])[] = [
  [/has to be set/, 'MGR_MISSING'],
  [/not found in RPG FDI/, 'MGR_NOT_FOUND'],
  [/is out and must be replaced/, 'MGR_OUT'],
  [/has unexpected status/, 'MGR_BAD_STATUS'],
  [/not coherent with financing synthesis/, 'FIN_SYNTHESIS'],
  [/not coherent according the service/, 'FIN_SERVICE'],
  [/Business Unit 3 \(expected True\)/, 'FIN_BU3_TICKED'],
  [/Business Unit 3 \(expected False\)/, 'FIN_BU3_UNTICKED'],
  [/No financing rule for BU3/, 'FIN_NO_RULE'],
];

/** A rule can fail for several reasons at once: the back end joins them with "; ". */
export function ruleCauses(detail: string): { part: string; cause: string | null }[] {
  return detail
    .split('; ')
    .filter((part) => part.trim())
    .map((part) => ({ part, cause: CAUSES.find(([pattern]) => pattern.test(part))?.[1] ?? null }));
}
