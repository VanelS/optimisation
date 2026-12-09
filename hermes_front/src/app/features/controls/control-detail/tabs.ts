export type Tab =
  | 'main'
  | 'results'
  | 'dispositions'
  | 'planning'
  | 'evidence'
  | 'rules'
  | 'versions'
  | 'occurrences'
  | 'history';

type TabAlias = Tab | 'run' | 'control-space' | 'ia-assistant';

/** URL segment (or `?tab=`), case-insensitive → tab. */
export const TAB_ROUTE_MAP: Record<string, TabAlias> = {
  synthese: 'main',
  main: 'main',
  resultats: 'results',
  results: 'results',
  jugements: 'dispositions',
  dispositions: 'dispositions',
  planning: 'planning',
  pieces: 'evidence',
  evidence: 'evidence',
  regles: 'rules',
  rules: 'rules',
  versions: 'versions',
  occurrences: 'occurrences',
  journal: 'history',
  history: 'history',
  run: 'run',
  'control-space': 'control-space',
  'ia-assistant': 'ia-assistant',
};

/** Canonical segment written to the URL for each tab. */
export const TAB_SEGMENT: Record<Tab, string> = {
  main: 'synthese',
  results: 'resultats',
  dispositions: 'jugements',
  planning: 'planning',
  evidence: 'pieces',
  rules: 'regles',
  versions: 'versions',
  occurrences: 'occurrences',
  history: 'journal',
};

export const TAB_LABEL: Record<Tab, string> = {
  main: 'TABS.MAIN',
  results: 'TABS.RESULTS',
  dispositions: 'TABS.DISPOSITIONS',
  planning: 'TABS.PLANNING',
  evidence: 'TABS.EVIDENCE',
  rules: 'TABS.RULES',
  versions: 'TABS.VERSIONS',
  occurrences: 'TABS.OCCURRENCES',
  history: 'TABS.JOURNAL',
};

export interface ResolvedTab {
  tab: Tab;
  /** The `run` alias opens the launch drawer. */
  launch: boolean;
  /** The `ia-assistant` alias opens the assistant on Results. */
  assistant: boolean;
  /** The `control-space` alias scrolls to the Control Space section of Main. */
  anchor: 'control-space' | null;
}

const lookup = (key: string | null | undefined): TabAlias | undefined =>
  key ? TAB_ROUTE_MAP[key.trim().toLowerCase()] : undefined;

/** `?tab=` wins over the path segment when valid; anything unknown falls back to Main. */
export function resolveTab(segment: string | null | undefined, queryTab?: string | null): ResolvedTab {
  const alias = lookup(queryTab) ?? lookup(segment) ?? 'main';
  const base: ResolvedTab = { tab: 'main', launch: false, assistant: false, anchor: null };
  switch (alias) {
    case 'run':
      return { ...base, launch: true };
    case 'control-space':
      return { ...base, anchor: 'control-space' };
    case 'ia-assistant':
      return { ...base, tab: 'results', assistant: true };
    default:
      return { ...base, tab: alias };
  }
}
