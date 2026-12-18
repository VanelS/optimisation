import { MAPPING_SOURCE, RULES_SOURCE_CONTROL_ID } from '../../../../core/execution-rules-source';
import { ChainRequest, ControlSummary } from '../../../../core/models';

/** The OD enrichment can start the categorization of manual entries once it succeeds (hermes_back `od_chain`). */
export const CHAIN_SOURCE_CONTROL = 'od_data_generation';
export const CHAIN_TARGET_CONTROL = RULES_SOURCE_CONTROL_ID;
/** Provided by the OD run itself (its `synthese_od.csv`). */
export const CHAIN_SYNTHESIS_SOURCE = 'synthese_od';

export const offersChain = (controlId: string): boolean => controlId === CHAIN_SOURCE_CONTROL;

/** Categorization sources the OD launch asks for: not the synthesis (from the OD), not the mapping (application rules). */
export function chainSourceNames(categorization: ControlSummary): { name: string; required: boolean }[] {
  const optional = new Set(categorization.optional_source_names ?? []);
  return [...new Set([...categorization.source_names, ...optional])]
    .filter((name) => name !== CHAIN_SYNTHESIS_SOURCE && name !== MAPPING_SOURCE)
    .map((name) => ({ name, required: !optional.has(name) }));
}

export function chainReady(categorization: ControlSummary, files: Record<string, string>): boolean {
  return chainSourceNames(categorization).every((s) => !s.required || !!files[s.name]);
}

/** The `chain` body of the OD launch: the champion version of the categorization and its ready files. */
export function chainRequest(categorization: ControlSummary, files: Record<string, string>): ChainRequest {
  const names = new Set(chainSourceNames(categorization).map((s) => s.name));
  return {
    control_id: CHAIN_TARGET_CONTROL,
    ...(categorization.champion ? { version: categorization.champion } : {}),
    sources: Object.fromEntries(Object.entries(files).filter(([name]) => names.has(name))),
  };
}
