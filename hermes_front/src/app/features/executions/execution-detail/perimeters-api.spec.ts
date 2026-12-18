import { HttpErrorResponse } from '@angular/common/http';
import { ExecutionDetail } from '../../../core/models';
import { perimetersFailure, regenerationError } from './perimeters-api';

const run = (
  status: string,
  transform_metrics: ExecutionDetail['transform_metrics'],
): ExecutionDetail =>
  ({
    run_id: 'r1',
    control_id: 'manual_entries_categorization',
    status,
    transform_metrics,
  }) as ExecutionDetail;

describe('perimetersFailure', () => {
  it('gives the cause recorded for a succeeded run whose workbook failed', () => {
    const failed = { perimeters_workbook: { status: 'failed', error: 'OSError: disque plein' } };
    expect(perimetersFailure(run('succeeded', failed))).toBe('OSError: disque plein');
  });

  it('reports a failure without a cause as an empty text', () => {
    expect(perimetersFailure(run('succeeded', { perimeters_workbook: { status: 'failed' } }))).toBe(
      '',
    );
  });

  it('says nothing once regenerated, for older runs, unfinished or failed runs', () => {
    const failed = { perimeters_workbook: { status: 'failed', error: 'x' } };
    expect(
      perimetersFailure(
        run('succeeded', { perimeters_workbook: { status: 'regenerated', file: 'a.xlsx' } }),
      ),
    ).toBeNull();
    expect(perimetersFailure(run('succeeded', { n_rows: 3 }))).toBeNull();
    expect(perimetersFailure(run('succeeded', null))).toBeNull();
    expect(perimetersFailure(run('running', failed))).toBeNull();
    expect(perimetersFailure(run('failed', failed))).toBeNull();
    expect(perimetersFailure(null)).toBeNull();
  });
});

describe('regenerationError', () => {
  it('keeps the server reason when it gives one', () => {
    const e = new HttpErrorResponse({
      status: 500,
      error: { detail: 'ValueError: colonne Entity absente' },
    });
    expect(regenerationError(e)).toBe('ValueError: colonne Entity absente');
  });

  it('falls back to the screen message otherwise', () => {
    expect(regenerationError(new HttpErrorResponse({ status: 0, error: null }))).toBeNull();
    expect(
      regenerationError(new HttpErrorResponse({ status: 422, error: { detail: [{ msg: 'x' }] } })),
    ).toBeNull();
  });
});
