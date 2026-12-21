import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../core/api';
import { ControlSummary } from '../../../core/models';
import { AuthService } from '../../../services/auth.service';
import { UrlStateService } from '../../../services/url-state.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../shared/status-badge.component';
import { ControlsSearchService } from '../controls-search.service';
import { SortKey, filterControls, nextSort, parseSort, serializeSort, sortControls } from './controls-sort';

export const PAGE_SIZE = 12;

@Component({
  selector: 'hermes-controls-list',
  imports: [RouterLink, TranslatePipe, IconComponent, EmptyStateComponent, SpinnerComponent, StatusBadgeComponent, ...FORMAT_PIPES],
  templateUrl: './controls-list.html',
  styleUrl: './controls-list.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ControlsList {
  private readonly api = inject(Api);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly urlState = inject(UrlStateService);
  protected readonly search = inject(ControlsSearchService);
  protected readonly auth = inject(AuthService);

  protected readonly sortKeys: { key: SortKey; label: string }[] = [
    { key: 'last_execution', label: 'CONTROLS.LIST.SORT_LAST_EXECUTION' },
    { key: 'label', label: 'CONTROLS.LIST.SORT_NAME' },
    { key: 'versions', label: 'CONTROLS.LIST.SORT_VERSIONS' },
  ];

  protected readonly controls = signal<ControlSummary[] | null>(null);
  protected readonly error = signal(false);

  private readonly params = toSignal(this.route.queryParamMap, { requireSync: true });
  private readonly urlQuery = computed(() => this.params().get('q') ?? '');
  protected readonly sort = computed(() => parseSort(this.params().get('sort')));
  private readonly requestedPage = computed(() => Math.max(1, Math.floor(Number(this.params().get('page'))) || 1));

  protected readonly filtered = computed(() =>
    sortControls(filterControls(this.controls() ?? [], this.search.query()), this.sort()),
  );
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.filtered().length / PAGE_SIZE)));
  protected readonly page = computed(() => Math.min(this.requestedPage(), this.pageCount()));
  protected readonly visible = computed(() => this.filtered().slice((this.page() - 1) * PAGE_SIZE, this.page() * PAGE_SIZE));

  constructor() {
    this.load();
    // URL → topbar search (first load, back/forward); trimmed compare keeps trailing spaces while typing.
    effect(() => {
      const q = this.urlQuery();
      if (q !== untracked(this.search.query).trim()) untracked(() => this.search.query.set(q));
    });
    // Topbar search → URL (a new query restarts at page 1).
    effect(() => {
      const q = this.search.query().trim();
      if (q !== untracked(this.urlQuery)) this.urlState.setParams(this.route, { q: q || null, page: null });
    });
    // Remembered for the "← Controls" link of the detail page.
    this.route.queryParamMap
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.urlState.setLastControlsUrl(this.router.url));
  }

  load(): void {
    this.error.set(false);
    this.controls.set(null);
    this.api.listControls().subscribe({
      next: (list) => this.controls.set(list),
      error: () => this.error.set(true),
    });
  }

  setSort(key: SortKey): void {
    this.urlState.setParams(this.route, { sort: serializeSort(nextSort(this.sort(), key)), page: null });
  }

  goTo(page: number): void {
    this.urlState.setParams(this.route, { page: page > 1 ? page : null });
  }

  clearSearch(): void {
    this.search.reset();
  }
}
