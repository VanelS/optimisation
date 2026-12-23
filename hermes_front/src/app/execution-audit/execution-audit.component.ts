import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { EmptyStateComponent } from '../shared/empty-state.component';
import { FORMAT_PIPES } from '../shared/format.pipes';
import { IconComponent } from '../shared/icon.component';
import { SpinnerComponent } from '../shared/spinner.component';
import { StatusBadgeComponent } from '../shared/status-badge.component';
import { httpErrorDetail, httpStatus, supportedManifest } from './audit-utils';
import { AuditAiDetailComponent } from './components/audit-ai-detail.component';
import { AuditBlockersComponent } from './components/audit-blockers.component';
import { AuditCoverageComponent } from './components/audit-coverage.component';
import { AuditDataPreviewComponent } from './components/audit-data-preview.component';
import { AuditFunnelComponent } from './components/audit-funnel.component';
import { AuditRuleActivityComponent } from './components/audit-rule-activity.component';
import { AuditRulesPanelComponent } from './components/audit-rules-panel.component';
import { AuditStepChoiceComponent } from './components/audit-step-choice.component';
import { AuditTimelineComponent } from './components/audit-timeline.component';
import { AuditVolumetryComponent } from './components/audit-volumetry.component';
import { ExecutionManifestComponent } from './components/execution-manifest.component';
import { AuditApiService } from './services/audit-api.service';

@Component({
  selector: 'app-execution-audit',
  imports: [
    RouterLink,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    StatusBadgeComponent,
    AuditTimelineComponent,
    ExecutionManifestComponent,
    AuditRulesPanelComponent,
    AuditVolumetryComponent,
    AuditFunnelComponent,
    AuditCoverageComponent,
    AuditBlockersComponent,
    AuditAiDetailComponent,
    AuditRuleActivityComponent,
    AuditDataPreviewComponent,
    AuditStepChoiceComponent,
  ],
  templateUrl: './execution-audit.component.html',
  styleUrl: './execution-audit.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ExecutionAuditComponent {
  private readonly api = inject(AuditApiService);

  /** Bound from the `:runId` route parameter. */
  readonly runId = input.required<string>();

  protected readonly res = rxResource({
    params: () => this.runId(),
    stream: ({ params }) => this.api.getAuditSummary$(params),
  });
  protected readonly audit = computed(() => (this.res.hasValue() ? this.res.value() : null));
  protected readonly notFound = computed(() => httpStatus(this.res.error()) === 404);
  protected readonly errorText = computed(() => httpErrorDetail(this.res.error()));

  protected readonly campaign = computed(() => this.audit()?.campaign_summary ?? null);
  protected readonly volumetry = computed(() => this.audit()?.fdi_stats ?? this.campaign()?.volumetry ?? null);
  protected readonly hasManifest = computed(() => supportedManifest(this.audit()?.execution_manifest) !== null);
  protected readonly sourceNames = computed(() => Object.keys(this.audit()?.sources ?? {}));
  protected readonly counts = computed(() => {
    const c = this.audit()?.status_counts ?? {};
    return (['ok', 'ko', 'pending'] as const).filter((k) => c[k] !== undefined).map((k) => ({ key: k, value: c[k] }));
  });
}
