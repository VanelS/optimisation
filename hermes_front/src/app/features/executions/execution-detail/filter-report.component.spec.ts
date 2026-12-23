import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { FilterReportTable } from './filter-report.component';

describe('FilterReportTable', () => {
  let fixture: ComponentFixture<FilterReportTable>;
  let el: HTMLElement;
  const row = (key: string) => [...el.querySelectorAll(`tr[data-filter="${key}"] > *`)].map((c) => c.textContent?.replace(/\s+/g, ' ').trim());

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(FilterReportTable);
    el = fixture.nativeElement as HTMLElement;
    fixture.componentRef.setInput('report', {
      start: 100,
      filters: [
        { key: 'empty_rows', removed: 0, remaining: 100 },
        { key: 'section_nt', removed: 10, remaining: 90 },
        { key: 'filtre_ajoute_demain', removed: 30, remaining: 60 },
      ],
      final: 60,
    });
    await fixture.whenStable();
  });

  it('goes from the dropped file to the remaining entries, one line per filter in order', () => {
    expect([...el.querySelectorAll('tbody tr')].map((tr) => tr.getAttribute('data-filter'))).toEqual([
      'start',
      'empty_rows',
      'section_nt',
      'filtre_ajoute_demain',
      'final',
    ]);
    expect(row('start')).toEqual(['EXECUTIONS.FILTERS.START', '', '100']);
    expect(row('section_nt')).toEqual(['EXECUTIONS.FILTERS.KEY.SECTION_NT', '−10', '90']);
    expect(row('final')).toEqual(['EXECUTIONS.FILTERS.FINAL', '−40', '60']);
  });

  it('keeps a filter that removed nothing, without a sign, and dims it', () => {
    expect(row('empty_rows')).toEqual(['EXECUTIONS.FILTERS.KEY.EMPTY_ROWS', '0', '100']);
    expect(el.querySelector('tr[data-filter="empty_rows"]')?.classList.contains('none')).toBe(true);
  });

  it('shows a filter it has no label for by its key', () => {
    expect(row('filtre_ajoute_demain')).toEqual(['filtre_ajoute_demain', '−30', '60']);
  });
});
