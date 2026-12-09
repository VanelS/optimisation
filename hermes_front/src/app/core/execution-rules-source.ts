import { RulesSource } from './models';

/** The only control whose run accepts `rules_source` (the back end answers 422 for any other). */
export const RULES_SOURCE_CONTROL_ID = 'manual_entries_categorization';
export const MAPPING_SOURCE = 'mapping_categorization';

export const supportsRulesSource = (controlId: string): boolean => controlId === RULES_SOURCE_CONTROL_ID;

/** Inline rules make the mapping file irrelevant: it is neither asked for nor sent. */
const dropsMapping = (controlId: string, rulesSource: RulesSource | null | undefined) =>
  supportsRulesSource(controlId) && rulesSource === 'inline';

/** Source names the launch form must ask for. */
export function executionSourceNames(
  controlId: string,
  sourceNames: readonly string[],
  rulesSource: RulesSource | null | undefined,
): string[] {
  return dropsMapping(controlId, rulesSource) ? sourceNames.filter((n) => n !== MAPPING_SOURCE) : [...sourceNames];
}

/** The `sources` body of execute / dry-run. */
export function executionSources(
  controlId: string,
  sources: Record<string, string>,
  rulesSource: RulesSource | null | undefined,
): Record<string, string> {
  if (!dropsMapping(controlId, rulesSource)) return { ...sources };
  return Object.fromEntries(Object.entries(sources).filter(([name]) => name !== MAPPING_SOURCE));
}

/** `rules_source` to send: only for the categorization control. */
export function rulesSourceParam(controlId: string, rulesSource: RulesSource | null | undefined): RulesSource | undefined {
  return supportsRulesSource(controlId) ? (rulesSource ?? undefined) : undefined;
}
