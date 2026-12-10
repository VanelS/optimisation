import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  OnInit,
  computed,
  effect,
  inject,
  input,
  untracked,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, NavigationEnd, Router, RouterLink, UrlTree } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { filter } from 'rxjs';
import { DraftRegistry } from '../../../services/draft-registry';
import { UrlStateService } from '../../../services/url-state.service';
import { BreadcrumbService } from '../../../shared/breadcrumb/breadcrumb.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { ControlHistory } from '../history/history';
import { ControlPlanningComponent } from '../planning/control-planning.component';
import { SECTION_SETTING_ID } from './control-definition';
import { ControlDetailStore } from './control-detail.store';
import { LaunchDrawerComponent } from './launch-drawer/launch-drawer';
import { DispositionsTab } from './panes/dispositions-tab';
import { EvidenceTab } from './panes/evidence-tab';
import { MainTab } from './panes/main-tab';
import { ExecutionChat } from '../../../shared/execution-chat/execution-chat';
import { OccurrencesTab } from './panes/occurrences-tab';
import { ResultsTab } from './panes/results-tab';
import { RulesTab } from './panes/rules-tab';
import { VersionsTab } from './panes/versions-tab';
import { TabMenuComponent, TabMenuItem } from './tab-menu';
import { TAB_LABEL, TAB_SEGMENT, Tab, resolveTab } from './tabs';

interface ControlDetailDraft {
  controlId: string;
  tab: Tab;
  controlDate: string;
  selectedVersion: string | null;
}

const isDraft = (p: unknown): p is ControlDetailDraft => {
  const d = p as ControlDetailDraft;
  return (
    typeof d === 'object' &&
    d !== null &&
    typeof d.controlId === 'string' &&
    typeof d.tab === 'string' &&
    d.tab in TAB_SEGMENT &&
    typeof d.controlDate === 'string' &&
    (d.selectedVersion === null || typeof d.selectedVersion === 'string')
  );
};

@Component({
  selector: 'hermes-control-detail',
  imports: [
    RouterLink,
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    TabMenuComponent,
    MainTab,
    ResultsTab,
    DispositionsTab,
    EvidenceTab,
    RulesTab,
    VersionsTab,
    OccurrencesTab,
    ControlPlanningComponent,
    ControlHistory,
    LaunchDrawerComponent,
    ExecutionChat,
  ],
  providers: [ControlDetailStore],
  templateUrl: './control-detail.html',
  styleUrl: './control-detail.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ControlDetail implements OnInit {
  readonly controlId = input.required<string>();
  readonly tabParam = input<string>('', { alias: 'tab' });
  /** Optional `:period` segment (YYYY-MM), sent as `period_key` when launching. */
  readonly period = input<string | null>(null);

  protected readonly store = inject(ControlDetailStore);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly breadcrumbs = inject(BreadcrumbService);
  private readonly drafts = inject(DraftRegistry);
  private readonly urlState = inject(UrlStateService);
  private readonly destroyRef = inject(DestroyRef);

  private readonly query = toSignal(this.route.queryParamMap, { requireSync: true });
  private readonly navigated = toSignal(this.router.events.pipe(filter((e) => e instanceof NavigationEnd)));

  protected readonly resolved = computed(() => resolveTab(this.tabParam(), this.query().get('tab')));
  protected readonly isSectionSetting = computed(() => this.controlId() === SECTION_SETTING_ID);
  /** Journal exists only for section_setting. */
  protected readonly tab = computed<Tab>(() => {
    const t = this.resolved().tab;
    return t === 'history' && !this.isSectionSetting() ? 'main' : t;
  });
  protected readonly launchOpen = computed(() => this.resolved().launch || this.query().get('launch') === '1');
  protected readonly assistantOpen = computed(() => this.resolved().assistant || this.query().get('assistant') === '1');
  protected readonly backLink = computed<UrlTree>(() => {
    this.navigated();
    return this.router.parseUrl(this.urlState.getLastControlsUrl());
  });

  protected readonly configItems = computed<TabMenuItem[]>(() => [this.item('rules'), this.item('versions')]);
  protected readonly historyItems = computed<TabMenuItem[]>(() =>
    this.isSectionSetting() ? [this.item('occurrences'), this.item('history')] : [this.item('occurrences')],
  );

  constructor() {
    effect(() => {
      const id = this.controlId();
      untracked(() => this.store.load(id));
    });
    // The service rebuilds crumbs from the URL on each navigation; re-apply ours after it.
    effect(() => {
      this.navigated();
      const id = this.controlId();
      const tab = this.tab();
      untracked(() =>
        this.breadcrumbs.setCustomCrumbs([
          { label: 'NAV.CONTROLS', url: '/controls' },
          { label: id, raw: true, url: `/controls/${encodeURIComponent(id)}` },
          { label: TAB_LABEL[tab] },
        ]),
      );
    });
  }

  /** Registered once inputs are bound: a queued draft restores synchronously on register. */
  ngOnInit(): void {
    const unregister = this.drafts.register<ControlDetailDraft>({
      type: 'control-detail',
      schemaVersion: 1,
      label: () => this.store.control()?.label ?? this.controlId(),
      serialize: () => ({
        controlId: this.controlId(),
        tab: this.tab(),
        controlDate: this.store.controlDate(),
        selectedVersion: this.store.selectedVersion(),
      }),
      validate: isDraft,
      restore: (d) => {
        this.store.controlDate.set(d.controlDate);
        this.store.selectedVersion.set(d.selectedVersion);
        void this.router.navigate(this.tabCommands(d.tab, d.controlId), { queryParams: { launch: 1 } });
      },
      clear: () => {
        this.store.controlDate.set('');
        this.store.selectedVersion.set(null);
      },
      isDirty: () => this.launchOpen() && (!!this.store.controlDate() || this.store.selectedVersion() !== null),
    });
    this.destroyRef.onDestroy(unregister);
  }

  protected tabLink(tab: Tab): UrlTree {
    return this.router.createUrlTree(this.tabCommands(tab));
  }

  protected openLaunch(): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { launch: 1 }, queryParamsHandling: 'merge' });
  }

  protected closeLaunch(): void {
    if (this.resolved().launch) {
      void this.router.navigate(this.tabCommands('main'), { replaceUrl: true });
    } else {
      void this.router.navigate([], {
        relativeTo: this.route,
        queryParams: { launch: null },
        queryParamsHandling: 'merge',
        replaceUrl: true,
      });
    }
  }

  private tabCommands(tab: Tab, id = this.controlId()): string[] {
    const period = this.period();
    return ['/controls', id, ...(period ? [period] : []), TAB_SEGMENT[tab]];
  }

  private item(tab: Tab): TabMenuItem {
    return { label: TAB_LABEL[tab], link: this.tabLink(tab), current: this.tab() === tab };
  }
}
