import { Routes } from '@angular/router';
import { mlAdminGuard } from './features/categorization-ml/ml-admin.guard';
import { environment } from './environments/environment';
import { HomeComponent } from './home/home.component';
import { authGuard } from './services/auth-guard';

export const AUTHENTICATED_ROLES = [
  environment.ADMIN,
  environment.USER,
  environment.USER_MANAGER,
  'controller',
  'manager',
  'admin',
];

export const routes: Routes = [
  {
    path: 'login',
    title: 'PAGE_TITLES.LOGIN',
    loadComponent: () => import('./login/login.component').then((m) => m.LoginComponent),
  },
  {
    path: 'sso',
    title: 'PAGE_TITLES.SSO',
    loadComponent: () => import('./components/sso/sso').then((m) => m.Sso),
  },
  { path: 'controle', redirectTo: 'controls', pathMatch: 'full' },
  {
    path: '',
    component: HomeComponent,
    canActivate: [authGuard],
    data: { roles: AUTHENTICATED_ROLES },
    children: [
      {
        path: '',
        pathMatch: 'full',
        title: 'PAGE_TITLES.DASHBOARD',
        loadComponent: () => import('./home/home-dashboard.component').then((m) => m.HomeDashboardComponent),
      },
      {
        path: 'admin/console',
        canActivate: [mlAdminGuard],
        title: 'PAGE_TITLES.ADMIN_CONSOLE',
        loadComponent: () =>
          import('./features/admin/admin-console.component').then((m) => m.AdminConsoleComponent),
      },
      {
        path: 'admin/categorization-ml',
        canActivate: [mlAdminGuard],
        title: 'PAGE_TITLES.ML_ADMIN',
        loadComponent: () =>
          import('./features/categorization-ml/categorization-ml-admin.component').then(
            (m) => m.CategorizationMlAdminComponent,
          ),
      },
      {
        path: 'admin/user-profiles',
        canActivate: [mlAdminGuard],
        title: 'PAGE_TITLES.USER_PROFILES',
        loadComponent: () =>
          import('./features/user-profiles/user-profiles-admin.component').then((m) => m.UserProfilesAdminComponent),
      },
      {
        path: 'charger-donnees',
        canActivate: [mlAdminGuard],
        title: 'PAGE_TITLES.LOADER',
        loadComponent: () => import('./loader/loader-page/loader-page.component').then((m) => m.LoaderPageComponent),
      },
      {
        path: 'parametres',
        canActivate: [mlAdminGuard],
        title: 'PAGE_TITLES.CREATE_CONTROL',
        loadComponent: () =>
          import('./controle-creation/controle-creation.component').then((m) => m.ControleCreationComponent),
      },
      {
        path: 'executions',
        title: 'PAGE_TITLES.EXECUTIONS',
        loadComponent: () =>
          import('./features/executions/executions-list/executions-list').then((m) => m.ExecutionsList),
      },
      {
        path: 'executions/:runId/audit',
        title: 'PAGE_TITLES.EXECUTION_AUDIT',
        loadComponent: () =>
          import('./execution-audit/execution-audit.component').then((m) => m.ExecutionAuditComponent),
      },
      {
        path: 'executions/:runId',
        title: 'PAGE_TITLES.EXECUTION_DETAIL',
        loadComponent: () =>
          import('./features/executions/execution-detail/execution-detail').then((m) => m.ExecutionDetail),
      },
      {
        path: 'controls',
        title: 'PAGE_TITLES.CONTROLS',
        loadComponent: () => import('./features/controls/controls-list/controls-list').then((m) => m.ControlsList),
      },
      { path: 'controls/:controlId', pathMatch: 'full', redirectTo: 'controls/:controlId/synthese' },
      {
        path: 'controls/:controlId/:tab',
        title: 'PAGE_TITLES.CONTROL',
        loadComponent: () =>
          import('./features/controls/control-detail/control-detail').then((m) => m.ControlDetail),
      },
      {
        path: 'controls/:controlId/:period/:tab',
        title: 'PAGE_TITLES.CONTROL',
        loadComponent: () =>
          import('./features/controls/control-detail/control-detail').then((m) => m.ControlDetail),
      },
      {
        path: 'analytics',
        title: 'PAGE_TITLES.ANALYTICS',
        loadComponent: () => import('./features/analytics/analytics-page').then((m) => m.AnalyticsPage),
      },
      {
        path: '404',
        title: 'PAGE_TITLES.NOT_FOUND',
        loadComponent: () => import('./not-found/not-found.component').then((m) => m.NotFoundComponent),
      },
      { path: 'not-found', redirectTo: '404' },
    ],
  },
  { path: '**', redirectTo: '404' },
];
