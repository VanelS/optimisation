import { CellValue, DatasetColumn } from '../../loader/models/sources.model';

/**
 * Wizard-only model. Named `Wizard*` so it never clashes with core/models.ts (ControlDefinition,
 * ControlRule there describe the API; this is the in-progress form).
 */

export const FAMILIES = ['reconciliation', 'completeness', 'consistency', 'referential', 'valuation', 'manual_entries'] as const;
export const CRITICALITIES = ['low', 'medium', 'high', 'critical'] as const;
/** The back end accepts exactly these periodicities. */
export const FREQUENCIES = ['monthly', 'quarterly', 'semi-annual', 'annual'] as const;
export type ControlFamily = (typeof FAMILIES)[number];
export type Criticality = (typeof CRITICALITIES)[number];
export type Frequency = (typeof FREQUENCIES)[number];

export interface StepNaming {
  name: string;
  code: string;
  controlId: string;
  description: string;
  family: ControlFamily | '';
  criticality: Criticality | '';
  frequency: Frequency | '';
  owner: string;
}

/** One loader dataset as a control source. */
export interface WizardSource {
  /** Source key in data_ingestion.sources (back-end identifier). */
  alias: string;
  label: string;
  mode: 'xlsx' | 'bdd';
  fileName: string;
  sheet: string | null;
  cellRange: string | null;
  sql: string | null;
  columns: DatasetColumn[];
  mapping: Record<string, string>;
  /** First rows, sent to SQL generation as context. */
  sample: CellValue[][];
  rowCount: number;
}

export interface WizardLogic {
  businessSpec: string;
  sql: string;
  /** Reference returned by /ai/sql-gen; required to use the SQL engine. */
  sqlRef: string | null;
  identityColumns: string[];
}

export const ACTION_TYPES = ['email', 'ticket', 'pdf_report', 'webhook', 'block'] as const;
export type ActionType = (typeof ACTION_TYPES)[number];
export type ActionTrigger = 'on_ko' | 'always';

export interface WizardAction {
  id: string;
  type: ActionType;
  trigger: ActionTrigger;
  config: Record<string, string>;
}

export interface ActionField {
  key: string;
  kind: 'text' | 'select' | 'textarea';
  required?: boolean;
  pattern?: RegExp;
  options?: readonly string[];
  mono?: boolean;
}

const EMAIL = '[^\\s@,;]+@[^\\s@,;]+\\.[^\\s@,;]+';
export const EMAIL_LIST = new RegExp(`^\\s*${EMAIL}(\\s*[,;]\\s*${EMAIL})*\\s*$`);
export const HTTPS_URL = /^https:\/\/[^\s/$.?#][^\s]*$/;

/** Per-type configuration fields (the template and the validation both read this table). */
export const ACTION_FIELDS: Record<ActionType, readonly ActionField[]> = {
  email: [
    { key: 'recipients', kind: 'text', required: true, pattern: EMAIL_LIST },
    { key: 'subject', kind: 'text' },
  ],
  ticket: [
    { key: 'queue', kind: 'text', required: true },
    { key: 'priority', kind: 'select', required: true, options: ['low', 'medium', 'high'] },
  ],
  pdf_report: [{ key: 'template_id', kind: 'text', required: true, mono: true }],
  webhook: [{ key: 'url', kind: 'text', required: true, pattern: HTTPS_URL, mono: true }],
  block: [{ key: 'reason', kind: 'textarea', required: true }],
};
export const ACTION_DEFAULTS: Record<ActionType, Record<string, string>> = {
  email: { recipients: '', subject: '' },
  ticket: { queue: '', priority: 'medium' },
  pdf_report: { template_id: '' },
  webhook: { url: '' },
  block: { reason: '' },
};

export interface WizardScheduling {
  active: boolean;
  /** Due date = period end + N days (back-end ScheduleUpdate.due_offset_days). */
  dueOffsetDays: number;
  dueInBusinessDays: boolean;
}

export interface WizardControlDefinition {
  naming: StepNaming;
  sources: WizardSource[];
  logic: WizardLogic;
  actions: WizardAction[];
  scheduling: WizardScheduling;
}

export interface WizardDraft {
  currentStep: number;
  definition: WizardControlDefinition;
}

export const WIZARD_STEPS = 4;

export function emptyDefinition(): WizardControlDefinition {
  return {
    naming: {
      name: '',
      code: '',
      controlId: '',
      description: '',
      family: '',
      criticality: '',
      frequency: '',
      owner: '',
    },
    sources: [],
    logic: { businessSpec: '', sql: '', sqlRef: null, identityColumns: [] },
    actions: [],
    scheduling: { active: false, dueOffsetDays: 5, dueInBusinessDays: true },
  };
}
