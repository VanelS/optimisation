import { ControlSummary } from '../../../core/models';
import { DEFAULT_SORT, filterControls, nextSort, parseSort, serializeSort, sortControls } from './controls-sort';

const ctrl = (control_id: string, label: string, versions: number, started_at?: string): ControlSummary => ({
  control_id,
  label,
  champion: 'v001',
  versions: Array.from({ length: versions }, (_, i) => `v00${i + 1}`),
  source_names: [],
  last_execution: started_at ? { run_id: 'r', status: 'succeeded', started_at } : null,
});

const list = [
  ctrl('section_setting', 'Section Setting', 3, '2026-12-04T18:53:00'),
  ctrl('section_parameterization', 'Paramétrage de Sections', 1),
  ctrl('manual_entries_categorization', 'Manual Entries', 4, '2026-12-09T15:06:00'),
  ctrl('od_data_generation', 'Génération OD', 3, '2026-12-07T12:22:00'),
];
const ids = (l: ControlSummary[]) => l.map((c) => c.control_id);

describe('controls-sort', () => {
  it('sorts by last execution, never-run last in both directions', () => {
    expect(ids(sortControls(list, { key: 'last_execution', dir: 'desc' }))).toEqual([
      'manual_entries_categorization',
      'od_data_generation',
      'section_setting',
      'section_parameterization',
    ]);
    expect(ids(sortControls(list, { key: 'last_execution', dir: 'asc' }))).toEqual([
      'section_setting',
      'od_data_generation',
      'manual_entries_categorization',
      'section_parameterization',
    ]);
  });

  it('sorts by name ignoring accents and by version count', () => {
    expect(ids(sortControls(list, { key: 'label', dir: 'desc' }))[0]).toBe('section_setting');
    expect(ids(sortControls(list, { key: 'label', dir: 'asc' }))[0]).toBe('od_data_generation');
    expect(ids(sortControls(list, { key: 'versions', dir: 'desc' }))[0]).toBe('manual_entries_categorization');
  });

  it('round-trips and flips the URL sort', () => {
    expect(parseSort(null)).toEqual(DEFAULT_SORT);
    expect(parseSort('-label')).toEqual({ key: 'label', dir: 'desc' });
    expect(parseSort('garbage')).toEqual(DEFAULT_SORT);
    expect(serializeSort({ key: 'versions', dir: 'asc' })).toBe('versions');
    expect(nextSort({ key: 'label', dir: 'asc' }, 'label')).toEqual({ key: 'label', dir: 'desc' });
    expect(nextSort({ key: 'label', dir: 'asc' }, 'last_execution')).toEqual({ key: 'last_execution', dir: 'desc' });
  });

  it('filters on label, id and code, accent-insensitive', () => {
    expect(ids(filterControls(list, 'parametrage'))).toEqual(['section_parameterization']);
    expect(ids(filterControls(list, 'OD_DATA'))).toEqual(['od_data_generation']);
    expect(filterControls(list, '  ')).toHaveLength(4);
  });
});
