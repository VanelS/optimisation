import { actionTarget, alertTarget, fold, toCsv, toDashboardStatus } from './dashboard-utils';

const run = { run_id: 'R1', at: '2026-12-04T18:53:00', status: 'failed' };

describe('dashboard-utils', () => {
  it('folds back-end occurrence statuses into pill states', () => {
    expect(toDashboardStatus('planned')).toBe('to_run');
    expect(toDashboardStatus('open')).toBe('to_run');
    expect(toDashboardStatus('validated')).toBe('done');
    expect(toDashboardStatus('waived')).toBe('done');
    expect(toDashboardStatus('late')).toBe('late');
    expect(toDashboardStatus('something_new')).toBe('to_run');
  });

  it('routes workboard actions', () => {
    expect(actionTarget({ control_id: 'c', primary_action: 'judge', last_run: run })).toEqual({
      commands: ['/executions', 'R1'],
      fragment: 'dispositions',
    });
    expect(actionTarget({ control_id: 'c', primary_action: 'judge', last_run: null }).commands).toEqual([
      '/controls',
      'c',
      'jugements',
    ]);
    for (const a of ['run', 'rerun'] as const) {
      expect(actionTarget({ control_id: 'c', primary_action: a, last_run: run })).toEqual({
        commands: ['/controls', 'c', 'synthese'],
        queryParams: { launch: '1' },
      });
    }
    for (const a of ['view', 'close', 'validate'] as const) {
      expect(actionTarget({ control_id: 'c', primary_action: a, last_run: run }).commands).toEqual(['/executions', 'R1']);
      expect(actionTarget({ control_id: 'c', primary_action: a }).commands).toEqual(['/controls', 'c', 'synthese']);
    }
  });

  it('routes each manager alert action to its own page', () => {
    expect(alertTarget({ control_id: 'c', action: 'judge' })).toEqual({ commands: ['/controls', 'c', 'jugements'] });
    expect(alertTarget({ control_id: 'c', action: 'rerun' })).toEqual({
      commands: ['/controls', 'c', 'synthese'],
      queryParams: { launch: '1' },
    });
    expect(alertTarget({ control_id: 'c', action: 'open' })).toEqual({ commands: ['/controls', 'c', 'synthese'] });
  });

  it('builds Excel-friendly CSV', () => {
    const csv = toCsv(['A', 'B'], [
      ['x;y', 'say "hi"'],
      ['=SUM(A1)', 3],
      [null, undefined],
    ]);
    expect(csv.startsWith('﻿')).toBe(true);
    expect(csv.slice(1).split('\r\n')).toEqual(['A;B', '"x;y";"say ""hi"""', "'=SUM(A1);3", ';', '']);
  });

  it('folds accents and case for search', () => {
    expect(fold('Léa Bernard')).toBe('lea bernard');
  });
});
