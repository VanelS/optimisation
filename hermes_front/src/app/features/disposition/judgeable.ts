import { JudgedRow } from '../../core/models';

/** Stable key of a judged row: a disposition is keyed by (identity, rule). */
export const rowKey = (r: JudgedRow): string => `${r.identity_key ?? ''}::${r.control_rule ?? ''}`;

/** Only unjudged anomalies with an identity and a rule can receive a disposition. */
export const isJudgeable = (r: JudgedRow): boolean =>
  !!r.identity_key && !!r.control_rule && !r.disposition && (r.control_status ?? '').toLowerCase() !== 'ok';
