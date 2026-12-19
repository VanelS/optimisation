import { ExecutionSummary } from '../../../core/models';
import { isTerminal, mergeRuns } from './executions-list';

const run = (run_id: string, status: string): ExecutionSummary => ({ run_id, status }) as ExecutionSummary;

describe('mergeRuns', () => {
  it('updates known runs in place and puts new runs on top', () => {
    const merged = mergeRuns([run('A', 'running'), run('B', 'failed')], [run('C', 'queued'), run('A', 'succeeded')]);
    expect(merged.map((e) => `${e.run_id}:${e.status}`)).toEqual(['C:queued', 'A:succeeded', 'B:failed']);
  });

  it('keeps runs missing from the first page when no status filter is active', () => {
    expect(mergeRuns([run('A', 'running')], [], false).map((e) => e.run_id)).toEqual(['A']);
  });

  it('drops active runs that left a status-filtered page, so polling can stop', () => {
    expect(mergeRuns([run('A', 'running'), run('B', 'running')], [run('B', 'running')], true).map((e) => e.run_id)).toEqual(['B']);
  });
});

describe('isTerminal', () => {
  it('treats a halted run as terminal: it is no longer refreshed and can be rerun', () => {
    expect(['succeeded', 'failed', 'halted'].map(isTerminal)).toEqual([true, true, true]);
    expect(['running', 'queued', '', null, undefined].map(isTerminal)).toEqual([false, false, false, false, false]);
  });

  it('drops nothing when a halted run is missing from a status-filtered page', () => {
    expect(mergeRuns([run('H1', 'halted')], [], true).map((e) => e.run_id)).toEqual(['H1']);
  });
});
