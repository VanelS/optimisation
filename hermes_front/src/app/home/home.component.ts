import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { filter, map } from 'rxjs';
import { initials } from '../core/format';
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
}
interface NavGroup {
  title: string;
  items: NavItem[];
  /** Whole group hidden unless the server role is admin. */
  adminOnly?: boolean;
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
  protected readonly isDashboard = computed(() => /^\/?([?#]|$)/.test(this.url()));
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
      adminOnly: true,
      items: [
        { label: 'NAV.SETTINGS', icon: 'plus', route: '/parametres' },
        { label: 'NAV.LOADER', icon: 'database', route: '/charger-donnees' },
        { label: 'NAV.ADMIN_CONSOLE', icon: 'settings', route: '/admin/console' },
        { label: 'NAV.ADMIN_CATEGORIZATION_ML', icon: 'layers', route: '/admin/categorization-ml' },
        { label: 'NAV.ADMIN_USER_PROFILES', icon: 'user', route: '/admin/user-profiles' },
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

  logout(): void {
    this.authenticate.logout();
  }
}
