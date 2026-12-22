import { TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { of } from 'rxjs';
import { Api } from '../../../../core/api';
import { MappingImport } from './mapping-import';
import { CategorizationImportPreview, ImportMode, RulesImportApi } from './rules-import-api';

const preview = (mode: ImportMode, extra: Partial<CategorizationImportPreview> = {}): CategorizationImportPreview => ({
  filename: 'stored.xlsx',
  champion: 'v003',
  rule_count: 2,
  rules_digest: `digest-${mode}`,
  rules: [],
  diff:
    mode === 'merge'
      ? { added: [], changed: [11], removed: [], unchanged: 1, kept: 5, details: [] }
      : { added: [], changed: [11], removed: [1, 2, 3, 4, 5], unchanged: 1, kept: 0, details: [] },
  macro_categories: [],
  criteria_columns: [],
  mode,
  result_count: mode === 'merge' ? 7 : 2,
  source_version: 'v003',
  source_outdated: false,
  ...extra,
});

describe('MappingImport', () => {
  const previews: [string, string, ImportMode][] = [];
  const saves: [string, string, string, boolean, ImportMode][] = [];
  let outdated = false;

  async function upload() {
    TestBed.configureTestingModule({
      providers: [
        provideTranslateService(),
        { provide: Api, useValue: { uploadInputChunked: () => of({ name: 'stored.xlsx' }) } },
        {
          provide: RulesImportApi,
          useValue: {
            preview: (id: string, filename: string, mode: ImportMode) => {
              previews.push([id, filename, mode]);
              return of(preview(mode, { source_outdated: outdated, source_version: outdated ? 'v002' : 'v003' }));
            },
            save: (id: string, filename: string, digest: string, promote: boolean, mode: ImportMode) => {
              saves.push([id, filename, digest, promote, mode]);
              return of({ control_id: id, version: 'v004', is_champion: false });
            },
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(MappingImport);
    fixture.componentRef.setInput('controlId', 'manual_entries_categorization');
    fixture.componentRef.setInput('champion', 'v003');
    // The reader's role may not promote (administration console): the import saves a version that waits.
    fixture.componentRef.setInput('canPromote', false);
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    const input = el.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'export.xlsx')] });
    input.dispatchEvent(new Event('change'));
    await fixture.whenStable();
    return { fixture, el };
  }

  beforeEach(() => {
    previews.length = 0;
    saves.length = 0;
    outdated = false;
  });

  it('previews the file as a replacement first, then as a merge when the user chooses it', async () => {
    const { fixture, el } = await upload();
    expect(previews).toEqual([['manual_entries_categorization', 'stored.xlsx', 'replace']]);
    expect(el.querySelector('.mode-replace')?.getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector('.count-kept')).toBeNull();

    el.querySelector<HTMLButtonElement>('.mode-merge')!.click();
    await fixture.whenStable();
    expect(previews[1]).toEqual(['manual_entries_categorization', 'stored.xlsx', 'merge']);
    expect(el.querySelector('.mode-merge')?.getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector('.count-kept')).not.toBeNull();
  });

  it('saves in the mode of the preview on screen, with its digest', async () => {
    const { fixture, el } = await upload();
    el.querySelector<HTMLButtonElement>('.mode-merge')!.click();
    await fixture.whenStable();

    el.querySelector<HTMLButtonElement>('.save-import')!.click();
    await fixture.whenStable();
    el.querySelector<HTMLButtonElement>('hermes-confirm-dialog .btn-primary')!.click();
    await fixture.whenStable();
    expect(saves).toEqual([['manual_entries_categorization', 'stored.xlsx', 'digest-merge', false, 'merge']]);
  });

  it('warns when the file was exported from another version than the champion', async () => {
    const fresh = await upload();
    expect(fresh.el.querySelector('.outdated')).toBeNull();

    TestBed.resetTestingModule();
    outdated = true;
    const old = await upload();
    expect(old.el.querySelector('.outdated')).not.toBeNull();
  });

  it('starts the next file as a replacement again', async () => {
    const { fixture, el } = await upload();
    el.querySelector<HTMLButtonElement>('.mode-merge')!.click();
    await fixture.whenStable();

    el.querySelector<HTMLButtonElement>('.cancel-import')!.click();
    await fixture.whenStable();
    const input = el.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'other.xlsx')] });
    input.dispatchEvent(new Event('change'));
    await fixture.whenStable();
    expect(previews[2][2]).toBe('replace');
  });
});
