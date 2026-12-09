import { DashboardStatus, ManagerAlert, OccRow } from '../../core/api/dashboard-api.service';

export interface NavTarget {
  commands: string[];
  queryParams?: Record<string, string>;
  fragment?: string;
}

/** Back-end occurrence statuses (planned, open, validated, waived, …) folded into the 6 pill states. */
const STATUS_MAP: Record<string, DashboardStatus> = {
  planned: 'to_run',
  open: 'to_run',
  to_run: 'to_run',
  in_progress: 'in_progress',
  to_judge: 'to_judge',
  late: 'late',
  blocked: 'blocked',
  done: 'done',
  validated: 'done',
  waived: 'done',
};

export const DASHBOARD_STATUSES: readonly DashboardStatus[] = [
  'late',
  'to_judge',
  'blocked',
  'in_progress',
  'to_run',
  'done',
];

export function toDashboardStatus(status: string): DashboardStatus {
  return STATUS_MAP[status] ?? 'to_run';
}

/** Where a workboard row's primary action leads. */
export function actionTarget(row: Pick<OccRow, 'control_id' | 'primary_action' | 'last_run'>): NavTarget {
  const run = row.last_run?.run_id;
  const synthese = ['/controls', row.control_id, 'synthese'];
  switch (row.primary_action) {
    case 'judge':
      return run
        ? { commands: ['/executions', run], fragment: 'dispositions' }
        : { commands: ['/controls', row.control_id, 'jugements'] };
    case 'run':
    case 'rerun':
      return { commands: synthese, queryParams: { launch: '1' } };
    default:
      return run ? { commands: ['/executions', run] } : { commands: synthese };
  }
}

/** Where a manager alert's action leads. */
export function alertTarget(alert: Pick<ManagerAlert, 'control_id' | 'action'>): NavTarget {
  const base = ['/controls', alert.control_id];
  if (alert.action === 'judge') return { commands: [...base, 'jugements'] };
  if (alert.action === 'rerun') return { commands: [...base, 'synthese'], queryParams: { launch: '1' } };
  return { commands: [...base, 'synthese'] };
}

/** Lower-case, accent-free text for search ("Léa" matches "lea"). */
export function fold(text: string): string {
  return text.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

type CsvValue = string | number | null | undefined;

/** Excel-friendly CSV: UTF-8 BOM, `;` separator, CRLF, quoted when needed, formula injection neutralised. */
export function toCsv(header: string[], rows: CsvValue[][]): string {
  const cell = (v: CsvValue): string => {
    if (v === null || v === undefined) return '';
    let s = String(v);
    if (typeof v === 'string' && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
    return /[";\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return '﻿' + [header, ...rows].map((r) => r.map(cell).join(';')).join('\r\n') + '\r\n';
}
