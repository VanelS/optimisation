import { ArtifactEntry } from '../../../core/models';
import { isBusinessFile, splitArtifacts } from './artifact-groups';

const file = (name: string, is_dir = false): ArtifactEntry => ({ name, path: `runs/r1/${name}`, size: 10, is_dir });

describe('isBusinessFile', () => {
  it('keeps spreadsheets and CSV, whatever the case', () => {
    expect(['rapport.xlsx', 'macro.XLSM', 'ancien.xls', 'lignes.csv', 'Export.CSV'].map(isBusinessFile)).toEqual([
      true,
      true,
      true,
      true,
      true,
    ]);
  });

  it('treats every other format as technical', () => {
    expect(['step4.parquet', 'dossier.zip', 'manifest.json', 'run.log', 'csv', 'notes', '', null].map(isBusinessFile)).toEqual([
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
    ]);
  });
});

describe('splitArtifacts', () => {
  it('puts business files first and folders with technical files, keeping the order', () => {
    const { business, technical } = splitArtifacts([
      file('step4.parquet'),
      file('rapport.xlsx'),
      file('evidence', true),
      file('lignes.csv'),
      file('dossier.zip'),
    ]);
    expect(business.map((a) => a.name)).toEqual(['rapport.xlsx', 'lignes.csv']);
    expect(technical.map((a) => a.name)).toEqual(['step4.parquet', 'evidence', 'dossier.zip']);
  });

  it('accepts a missing list', () => {
    expect(splitArtifacts(null)).toEqual({ business: [], technical: [] });
  });
});
