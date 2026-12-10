/**
 * Actions the assistant may PROPOSE inside an answer (hermes_back chat_service.py,
 * "PROPOSITIONS À CONFIRMER"). The model's text is untrusted: a block is parsed strictly,
 * anything unexpected is dropped, and nothing here applies an action. The UI shows a card
 * and the user decides.
 */

const START = '<<<HERMES_ACTION>>>';
const END = '<<<END_HERMES_ACTION>>>';
const CONTROLS = ['books', 'service', 'manager', 'financing'] as const;
const STATUSES = ['KO', 'PENDING', 'OK'] as const;
const RULES = ['service', 'unit_mgr', 'section_mgr', 'mgr_hierarchy', 'unit_mgr_authorized', 'financing', 'books_coherency'];
const OPERATIONS = ['add', 'update', 'deactivate', 'activate'];
const MAX_OPERATIONS = 50;

export interface FilterAction {
  type: 'filter';
  control?: (typeof CONTROLS)[number];
  status?: (typeof STATUSES)[number];
  ko_rules?: string[];
  search?: string;
}

/** Row operations on the settings tables; the back end validates them before any save. */
export interface SettingsAction {
  type: 'settings';
  operations: Record<string, unknown>[];
}

export type AssistantAction = FilterAction | SettingsAction;

export interface ParsedAssistantMessage {
  /** The answer without its action blocks. */
  text: string;
  actions: AssistantAction[];
}

export function parseAssistantMessage(content: string): ParsedAssistantMessage {
  const actions: AssistantAction[] = [];
  let text = '';
  let rest = content;
  for (let start = rest.indexOf(START); start >= 0; start = rest.indexOf(START)) {
    text += rest.slice(0, start);
    const end = rest.indexOf(END, start);
    // An unterminated block (answer cut by the output limit) is dropped with what follows it.
    const body = rest.slice(start + START.length, end < 0 ? undefined : end);
    rest = end < 0 ? '' : rest.slice(end + END.length);
    const action = end < 0 ? null : toAction(body);
    if (action && !actions.some((a) => a.type === action.type)) actions.push(action);
  }
  return { text: (text + rest).trim(), actions };
}

function toAction(body: string): AssistantAction | null {
  let value: unknown;
  try {
    value = JSON.parse(body);
  } catch {
    return null;
  }
  if (!isRecord(value)) return null;
  if (value['type'] === 'filter') return toFilter(value);
  if (value['type'] === 'settings') return toSettings(value);
  return null;
}

function toFilter(value: Record<string, unknown>): FilterAction | null {
  const action: FilterAction = { type: 'filter' };
  const control = CONTROLS.find((c) => c === value['control']);
  if (control) action.control = control;
  const status = STATUSES.find((s) => s === value['status']);
  if (status) action.status = status;
  const rules = Array.isArray(value['ko_rules']) ? value['ko_rules'].filter((r): r is string => RULES.includes(r as string)) : [];
  if (rules.length) action.ko_rules = [...new Set(rules)];
  const search = typeof value['search'] === 'string' ? value['search'].trim().slice(0, 200) : '';
  if (search) action.search = search;
  return Object.keys(action).length > 1 ? action : null;
}

function toSettings(value: Record<string, unknown>): SettingsAction | null {
  const operations = Array.isArray(value['operations']) ? value['operations'] : [];
  const valid = operations.filter(
    (o): o is Record<string, unknown> => isRecord(o) && OPERATIONS.includes(o['op'] as string) && typeof o['sheet'] === 'string',
  );
  if (!valid.length || valid.length !== operations.length || valid.length > MAX_OPERATIONS) return null;
  return { type: 'settings', operations: valid };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
