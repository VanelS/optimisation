import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { JudgedRow } from '../../../core/models';
import { ExplorerPage } from './explorer.model';
import { RowsExplorer } from './rows-explorer';

const PAGE: ExplorerPage = {
  run_id: 'R1',
  control_id: 'od_data_generation',
  control_version: 'v001',
  identity_columns: ['Key'],
  columns: [
    { name: 'Key', group: 'entry', kind: 'text', default_visible: true },
    { name: 'control_status', group: 'control', kind: 'status', default_visible: true },
  ],
  selected: ['Key', 'control_status'],
  total: 1,
  total_all: 1,
  limit: 100,
  offset: 0,
  rows: [
    {
      identity_key: 'k1',
      control_status: 'ko',
      control_rule: 'pci_missing',
      control_detail: null,
      disposition: null,
      values: { Key: 'K1', control_status: 'ko' },
    } as unknown as ExplorerPage['rows'][number],
  ],
};

/** The rows of an enrichment phase are read, never judged: no selection, no batch, no row opening. */
describe('RowsExplorer, read-only', () => {
  const render = async (readOnly: boolean) => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting(), provideTranslateService()] });
    const fixture = TestBed.createComponent(RowsExplorer);
    fixture.componentRef.setInput('runId', 'R1');
    fixture.componentRef.setInput('readOnly', readOnly);
    const opened: JudgedRow[] = [];
    fixture.componentInstance.judgeRow.subscribe((row) => opened.push(row));
    await fixture.whenStable();
    TestBed.inject(HttpTestingController)
      .expectOne((r) => r.url.endsWith('/executions/R1/rows-explorer'))
      .flush(PAGE);
    await fixture.whenStable();
    return { el: fixture.nativeElement as HTMLElement, opened };
  };

  it('keeps the judging tools in the normal table', async () => {
    const { el, opened } = await render(false);

    expect(el.querySelectorAll('input[type="checkbox"]').length).toBe(2);
    expect(el.querySelector('[data-action="judge-lot"]')).not.toBeNull();
    el.querySelector<HTMLElement>('tbody tr')!.click();
    expect(opened.length).toBe(1);
  });

  it('shows the same rows without any judging tool when read-only', async () => {
    const { el, opened } = await render(true);

    expect(el.querySelectorAll('tbody tr').length).toBe(1);
    expect(el.querySelectorAll('input[type="checkbox"]').length).toBe(0);
    expect(el.querySelector('[data-action="judge-lot"]')).toBeNull();
    expect(el.querySelector('[data-action="export"]')).not.toBeNull();
    el.querySelector<HTMLElement>('tbody tr')!.click();
    expect(opened.length).toBe(0);
  });
});
