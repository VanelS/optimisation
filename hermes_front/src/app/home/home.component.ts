import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { filter, map } from 'rxjs';
import { initials } from '../core/format';
import { ToastService } from '../core/toast.service';
import { ControlsSearchService } from '../features/controls/controls-search.service';
import { AuthService } from '../services/auth.service';
import { Authenticate } from '../services/authenticate';
import { LocalStorage } from '../services/local-storage';
import { ViewModeService } from '../services/view-mode.service';
import { AssistantPanelComponent } from '../shared/assistant-panel/assistant-panel.component';
import { BreadcrumbComponent } from '../shared/breadcrumb/breadcrumb.component';
import { HermesMarkComponent } from '../shared/hermes-mark.component';
import { IconComponent, IconName } from '../shared/icon.component';
import { LanguageSwitcherComponent } from '../shared/language-switcher.component';
import { PeriodSelectorComponent } from '../shared/period-selector.component';
import { RoleSwitchComponent } from '../shared/role-switch.component';

interface NavItem {
  label: string;
  icon: IconName;
  route: string;
  fragment?: string;
  exact?: boolean;
  adminOnly?: boolean;
}
interface NavGroup {
  title: string;
  items: NavItem[];
}

const COLLAPSED_KEY = 'sidebar-collapsed';

@Component({
  selector: 'app-home',
  imports: [
    RouterOutlet,
    RouterLink,
    RouterLinkActive,
    TranslatePipe,
    IconComponent,
    HermesMarkComponent,
    BreadcrumbComponent,
    RoleSwitchComponent,
    PeriodSelectorComponent,
    LanguageSwitcherComponent,
    AssistantPanelComponent,
  ],
  templateUrl: './home.component.html',
  styleUrl: './home.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class HomeComponent {
  private readonly authenticate = inject(Authenticate);
  private readonly storage = inject(LocalStorage);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly viewMode = inject(ViewModeService);
  protected readonly auth = inject(AuthService);
  protected readonly search = inject(ControlsSearchService);

  protected readonly isCollapsed = signal(this.storage.get<boolean>(COLLAPSED_KEY) ?? false);
  private readonly url = toSignal(
    this.router.events.pipe(
      filter((e): e is NavigationEnd => e instanceof NavigationEnd),
      map((e) => e.urlAfterRedirects),
    ),
    { initialValue: this.router.url },
  );
  protected readonly isControlsRoute = computed(() => /^\/controls(\?|$)/.test(this.url()));
  protected readonly user = this.authenticate.currentUser;
  protected readonly fullname = this.authenticate.fullname;
  protected readonly initials = computed(() => initials(this.fullname()));

  protected readonly groups: NavGroup[] = [
    { title: 'NAV.GROUP_WORK', items: [{ label: 'NAV.DASHBOARD', icon: 'dashboard', route: '/', exact: true }] },
    {
      title: 'NAV.GROUP_CONTROLS',
      items: [
        { label: 'NAV.CATALOG', icon: 'shield', route: '/controls' },
        { label: 'NAV.RECENT_EXECUTIONS', icon: 'zap', route: '/executions' },
      ],
    },
    {
      title: 'NAV.GROUP_ANALYSIS',
      items: [
        { label: 'NAV.ANALYTICS', icon: 'trend', route: '/analytics', exact: true },
        { label: 'NAV.REPORTS', icon: 'chart', route: '/analytics', fragment: 'reporting' },
      ],
    },
    {
      title: 'NAV.GROUP_ADMIN',
      items: [
        { label: 'NAV.SETTINGS', icon: 'settings', route: '/parametres' },
        { label: 'NAV.LOADER', icon: 'database', route: '/charger-donnees' },
        { label: 'NAV.ADMIN_CATEGORIZATION_ML', icon: 'layers', route: '/admin/categorization-ml', adminOnly: true },
        { label: 'NAV.ADMIN_USER_PROFILES', icon: 'user', route: '/admin/user-profiles', adminOnly: true },
      ],
    },
  ];

  toggle(): void {
    this.isCollapsed.update((v) => !v);
    this.storage.set(COLLAPSED_KEY, this.isCollapsed());
  }

  /** Team load lives in the manager overview. */
  openTeam(): void {
    this.viewMode.setMode('manager');
    void this.router.navigateByUrl('/');
  }

  notifications(): void {
    this.toast.show('TOPBAR.NO_NOTIFICATIONS', true);
  }

  logout(): void {
    this.authenticate.logout();
  }
}
