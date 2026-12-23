import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { AuditStepChoiceComponent } from './audit-step-choice.component';

describe('AuditStepChoiceComponent', () => {
  let fixture: ComponentFixture<AuditStepChoiceComponent>;
  let el: HTMLElement;
  const show = async (metrics: Record<string, unknown> | null) => {
    fixture.componentRef.setInput('metrics', metrics);
    await fixture.whenStable();
  };
  const enrichment = { transform_metrics: { filter_report: { start: 100, filters: [{ key: 'section_nt', removed: 10, remaining: 90 }], final: 90 } } };

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(AuditStepChoiceComponent);
    el = fixture.nativeElement as HTMLElement;
  });

  it('shows the chosen steps, who chose, and what became of the proposals of pass 2', async () => {
    await show({
      fusion: { steps: { selection: { rules_pass1: true, rules_pass2: true, q1: true, ml: false, ai: false, preexisting: false }, by_name: 'Ada', at: '2026-12-23T10:00:00Z' } },
      campaign_summary: { steps: [{ id: 'rules_pass2', details: { proposed: 40, kept: 30, replaced: { q1: 10 } } }] },
    });

    const played = [...el.querySelectorAll<HTMLElement>('[data-block="steps"] li[data-played="true"]')].map((li) => li.dataset['step']);
    expect(played).toEqual(['rules_pass1', 'rules_pass2', 'q1']);
    expect(el.querySelector('[data-block="steps"] .who')?.textContent).toContain('EXECUTIONS.FUSED.CHOSEN_BY');
    expect(el.querySelector('[data-block="steps"] [data-pass2]')).not.toBeNull();
  });

  it('shows the filters of the two phases as one report', async () => {
    await show({ enrichment, campaign_summary: { filters: { start: 90, filters: [{ key: 'not_fdi', removed: 30, remaining: 60 }], final: 60 } } });

    const rows = [...el.querySelectorAll('[data-block="filters"] tbody tr')].map((tr) => tr.getAttribute('data-filter'));
    expect(rows).toEqual(['start', 'section_nt', 'not_fdi', 'final']);
  });

  it('draws nothing for a run without chosen steps nor counted filters', async () => {
    await show({ fdi_rows: 2 });
    expect(el.querySelector('[data-block]')).toBeNull();

    await show(null);
    expect(el.querySelector('[data-block]')).toBeNull();
  });
});
