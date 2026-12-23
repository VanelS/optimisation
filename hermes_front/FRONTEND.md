# Hermes Front End — Technical Documentation

> Scope: the Angular application in `hermes_front/`. Back end (`hermes_back/`, FastAPI) is documented only where it is the counterpart of a front-end call.
> Method: every statement below comes from files read in the repository. Anything absent is marked **"Not found in the code"**. Paths are relative to `hermes_front/` unless they start with `hermes_back/`.
> Output location: there is no `docs/` folder in the repository, so this file lives at `hermes_front/FRONTEND.md`.

## Table of contents

1. [Overview](#1-overview)
2. [Technology stack](#2-technology-stack)
3. [Project structure](#3-project-structure)
4. [Routing and navigation](#4-routing-and-navigation)
5. [Components and pages](#5-components-and-pages)
6. [Services, state and business logic](#6-services-state-and-business-logic)
7. [Authentication and security](#7-authentication-and-security)
8. [Design system: colors, theme and styling](#8-design-system-colors-theme-and-styling)
9. [Front end <-> Back end integration](#9-front-end---back-end-integration)
10. [Configuration and environments](#10-configuration-and-environments)
11. [Build, run and deploy](#11-build-run-and-deploy)
12. [Testing](#12-testing)
13. [Known limitations and technical debt](#13-known-limitations-and-technical-debt)

---

## 1. Overview

### 1.1 Purpose

Hermes is a single-page application for **financial data control** ("LOD 1.2" appears in the browser title and the sidebar brand: `src/index.html`, `src/app/home/home.component.html`). From the code, users can:

| Capability | Where it lives | Source |
|---|---|---|
| Sign in through corporate SSO and keep a session that locks after inactivity | Login, SSO landing, session lock overlay | `src/app/login/`, `src/app/components/sso/`, `src/app/services/session-coordinator.ts` |
| See a personal work board (controller) or a closing overview (manager) for a month | Dashboard | `src/app/features/dashboard/` |
| Browse controls, open one, see results, launch a run (with a dry run), manage versions, rules, planning, attachments | Controls | `src/app/features/controls/` |
| Follow executions, inspect rows, record a judgement (accepted / rejected / to follow) on anomalies | Executions, disposition panel | `src/app/features/executions/`, `src/app/features/disposition/` |
| Audit an execution (timeline, sources, rules, campaign funnel, AI detail, data preview) | Execution audit | `src/app/execution-audit/` |
| Review AI/rule/ML category proposals line by line, in bulk, or by filter; close and reopen an analysis; import/export Excel | Categorization evaluations | `src/app/features/executions/categorization-evaluations/` |
| Create a control through a 4-step wizard | Control creation | `src/app/controle-creation/` |
| Load Excel / SQLite data and save reusable dataset descriptors | Data loader | `src/app/loader/` |
| Chat with an AI assistant about an execution or in a global assistant panel | Chat components | `src/app/shared/execution-chat/`, `src/app/shared/assistant-panel/`, `src/app/shared/rule-suggestion-chat/` |
| View trends and section-setting reporting charts | Analytics | `src/app/features/analytics/` |
| Administer the ML categorization pipeline and user business profiles (admin only) | Admin | `src/app/features/categorization-ml/`, `src/app/features/user-profiles/` |
| Use the UI in French or English | i18n | `public/i18n/fr.json`, `public/i18n/en.json` |

### 1.2 High-level architecture

```mermaid
flowchart LR
    subgraph Browser["Browser (Angular 21 SPA, zoneless, standalone)"]
        direction TB
        Shell["HomeComponent<br/>(sidebar + topbar + router-outlet)"]
        Pages["Lazy-loaded pages<br/>(features/*, loader, controle-creation, execution-audit)"]
        Shared["shared/* components<br/>(chat, panels, badges)"]
        Services["Services & stores<br/>(signals)"]
        Api["Api / SourcesApiService /<br/>DashboardApiService / AuditApiService"]
        Interc["Interceptors<br/>credentials + session"]
        Sess["SessionCoordinator<br/>(idle lock, multi-tab, drafts)"]
        Shell --> Pages --> Shared
        Pages --> Services --> Api --> Interc
        Sess --> Interc
    end
    Static["nginx :8080<br/>(static files + /env.js)"]
    Back["hermes_back (FastAPI)<br/>/api/*"]
    IdP["Corporate SSO (OIDC)"]
    Browser -- "HTML/JS/CSS, /i18n/*.json, env.js" --> Static
    Interc -- "HTTPS + cookies + X-CSRF-Token" --> Back
    Back -- "OIDC code flow" --> IdP
```

Key architectural traits (all verified in code):

- **Standalone bootstrap, no NgModule**: `src/main.ts` calls `bootstrapApplication(AppComponent, appConfig)`.
- **Zoneless change detection**: `provideZonelessChangeDetection()` in `src/app/app.config.ts`.
- **Signals-first state**: components and services use `signal()`, `computed()`, `effect()`, `input()`, `output()`. There is no NgRx.
- **Lazy routes**: every child route of the shell uses `loadComponent` (`src/app/app.routes.ts`).
- **Runtime configuration**: the API URL and role names come from `window.env`, set by `public/env.js` loaded in `src/index.html` (not from Angular `environment.*.ts` build files).

---

## 2. Technology stack

### 2.1 Runtime dependencies (`package.json`)

| Technology | Version (declared) | Role |
|---|---|---|
| Angular (`@angular/core`, `common`, `compiler`, `forms`, `platform-browser`, `router`) | `^21.0.6` | Framework |
| `@angular/cdk` | `^21.0.0` | Used for `A11yModule` focus trap (`cdkTrapFocus`) in `features/disposition/disposition-panel.ts` and `features/executions/categorization-evaluations/evaluation-panel.ts`. Only these two imports were found. |
| `@MyCompany/neo-ng` | `^20.3.0` | MyCompany "Neo" UI kit. Only `@MyCompany/neo-ng/icon` (`NeoIconComponent`) is imported in the sources (17 files). |
| `@MyCompany/design-tokens` | `^5.10.0` | Imported in `src/styles.scss`: `web/css/variables.css` and the icon font `web/assets/fonts/icons/symbols_89C3.css` |
| `@ngx-translate/core` | `^17.0.0` | i18n (`TranslatePipe`, `TranslateService`) |
| `@ngx-translate/http-loader` | `^17.0.0` | Loads `/i18n/{lang}.json` |
| `rxjs` | `~7.8.0` | Async streams (HTTP, routing events) |
| `tslib` | `^2.3.0` | TS helpers (`importHelpers: true`) |

### 2.2 Development dependencies

| Technology | Version | Role |
|---|---|---|
| TypeScript | `~5.9.2` | Language. `strict`, `noImplicitOverride`, `noPropertyAccessFromIndexSignature`, `noImplicitReturns`, `noFallthroughCasesInSwitch`, target `ES2022`, module `preserve` (`tsconfig.json`) |
| `@angular/cli`, `@angular/build`, `@angular-devkit/build-angular` | `^21.0.0` | Build tooling. The active builder is `@angular/build:application` (`angular.json`) |
| Vitest | `^4.0.8` | Unit tests, run through `@angular/build:unit-test` (`angular.json`, `tsconfig.spec.json` has `vitest/globals`) |
| `jsdom` | `^27.1.0` | DOM for unit tests |
| `@playwright/test` | `^1.64.1` | End-to-end tests (`playwright.config.ts`, `e2e/`) |
| ESLint `^9.39.5`, `typescript-eslint ^8.72.0`, `@angular-eslint/*` `^21.4.0` | | Linting (`eslint.config.js`) |
| `ngx-build-plus` | `^20.0.0` | Listed in `package.json`; **not referenced** in `angular.json` (the builder is `@angular/build:application`) |
| Prettier | config embedded in `package.json` | `printWidth 100`, `tabWidth 2`, `singleQuote true`, Angular parser for `*.html`. The `prettier` package itself is not in the dependency lists. |

### 2.3 Cross-cutting facts

| Topic | Finding | Source |
|---|---|---|
| Node / npm | Package manager `npm@10.9.2` (`packageManager`). Jenkins node label `node22.16.0-npm10.9.2`. Docker build image `ubi9/nodejs-20`. No `engines` field. | `package.json`, `Jenkinsfile`, `Dockerfile` |
| Architecture style | Standalone components only (ESLint rule bans `NgModule`), signals, lazy routes | `eslint.config.js`, `src/app/app.routes.ts` |
| NgModules | None in the source. One ESLint rule forbids them. | `eslint.config.js` |
| UI libraries | `@MyCompany/neo-ng` (icons only), Angular CDK (focus trap only). **No** Angular Material, Bootstrap, Tailwind or PrimeNG. | `package.json`, grep of imports |
| State management | Services with signals. No NgRx. `ControlDetailStore` is a component-scoped injectable. | `src/app/features/controls/control-detail/control-detail.store.ts` |
| Charts | No chart library. Hand-drawn inline SVG components. | `src/app/features/analytics/*.ts` |
| Testing | Vitest (unit) + Playwright (e2e). No Karma/Jasmine/Jest/Cypress config. | `angular.json`, `playwright.config.ts` |
| Lint / format | ESLint 9 flat config; Prettier settings in `package.json`; `.editorconfig` (UTF-8, 2 spaces, single quotes in TS) | `eslint.config.js`, `.editorconfig` |
| Git hooks | `.githooks/pre-commit` runs `validate.mjs --fast --staged`; `pre-push` runs `validate.mjs --full --range`; installed by the `prepare` script | `.githooks/*`, `scripts/install-hooks.mjs` |
| CI | `Jenkinsfile` (MyCompany shared library): checkout, Sonar, Checkmarx SAST/SCA, OpenShift image build | `Jenkinsfile` |
| Fonts | Self-hosted `@font-face` (no external host): Schibsted Grotesk, Hanken Grotesk, IBM Plex Mono | `src/styles/_fonts.scss`, files in `src/styles/fonts/` |

### 2.4 Notes on `README.md`

`README.md` is the stock Angular CLI text. It says unit tests use **Karma** and that `ng e2e` is available; both statements are **outdated** compared with the code (Vitest and Playwright, see sections 11 and 12).

---

## 3. Project structure

### 3.1 Annotated tree of `src/`

```
src/
├── index.html                  Host page: <app-root>, loads env.js, title "Hermes - LOD 1.2"
├── main.ts                     bootstrapApplication(AppComponent, appConfig)
├── styles.scss                 Global styles + CSS variables (1016 lines)
├── styles/
│   └── _charte.scss            SCSS design tokens (colors, type, spacing, shadows); `@use ... as c`
└── app/
    ├── app.component.ts|html   Root: <router-outlet>, toast host, session lock overlay
    ├── app.config.ts           Providers: zoneless, router, HTTP + interceptors, ngx-translate, title strategy
    ├── app.routes.ts           All routes (login, sso, shell with lazy children)
    ├── environments/
    │   └── environment.ts      Reads window.env (runtime config)
    ├── components/sso/         SSO landing page (draft resume/discard)
    ├── login/                  Login page
    ├── not-found/              404 page
    ├── home/                   Shell: sidebar + topbar; home-dashboard (controller/manager switch)
    ├── core/                   Cross-feature infrastructure
    │   ├── api.ts              Main HTTP facade (class Api, 113 methods)
    │   ├── api/                sources-api.service.ts, dashboard-api.service.ts
    │   ├── models.ts           ~1,500 lines of API/domain interfaces
    │   ├── models/sources.model.ts
    │   ├── credentials.interceptor.ts, session-interceptor.ts
    │   ├── hermes-title-strategy.ts, link.service.ts   Page titles
    │   ├── toast.service.ts, identity.ts
    │   ├── format.ts, diff.ts, chat-context.ts, categorization-expression.ts,
    │   │   mapping-correction.ts, execution-rules-source.ts
    ├── services/               Auth, guards, session, drafts, storage, URL state, view mode, period
    ├── shared/                 Reusable components, pipes, directive
    ├── features/               Feature areas
    │   ├── dashboard/          controller-workboard, manager-overview, status pill
    │   ├── controls/           controls-list, control-detail (+store, planning, history, section-setting-results)
    │   ├── executions/         executions-list, execution-detail, rows-grid, rerun-confirmation, categorization-evaluations/
    │   ├── disposition/        disposition-panel, categorization-dossier, audit-evidence, build-decision-view
    │   ├── analytics/          analytics-page + SVG charts
    │   ├── categorization-ml/  ML admin console + guard + model types
    │   └── user-profiles/      CC&C / DATR profile admin
    ├── execution-audit/        Audit page + 10 sub-components, models, AuditApiService
    ├── controle-creation/      4-step wizard (steps/, shared/stepper, services/, models/, utils/)
    └── loader/                 Data loader (loader-page, config-panel, dataset-rail, excel-grid, schema-tree, services/)
public/                         Static assets copied to the web root: env.js, env.template.js, logos, favicon, i18n/
e2e/                            Playwright specs (buttons/, navigation/)
scripts/                        validate.mjs, check-i18n.mjs, check-protected.mjs, install-hooks.mjs, protected-files.json
```

Counts (measured): 138 non-spec `.ts` files in `src/app`, 83 spec files in `src`, 13 spec files in `e2e`.

### 3.2 Role of the main folders

| Folder | Role |
|---|---|
| `core/` | HTTP facade, interceptors, API models, title/link services, pure helpers. ESLint allows direct `HttpClient` here and in tests only. |
| `services/` | Authentication (`authenticate.ts`, `auth.service.ts`), guards, session lifecycle, draft persistence, local storage wrapper, URL state, view mode, period selection |
| `shared/` | Components used by several features (chat, assistant panel, badges, spinner, toast, breadcrumb, period selector, role switch, session overlay), 3 pipes + 1 markdown pipe, 1 directive |
| `features/` | One folder per business area |
| `home/` | Application shell |
| `environments/` | A single `environment.ts` reading runtime config. There are no `environment.prod.ts` / `environment.development.ts` files. |
| `public/` | Assets served at the site root (`angular.json` assets glob: `public/**/*` to `.`) |

### 3.3 Naming conventions and patterns

Stated in `AGENTS.md` and enforced partly by `eslint.config.js`:

| Convention | Rule | Observed |
|---|---|---|
| Files | `kebab-case` | Mixed: newer files drop the `.component` suffix (`controls-list.ts`, `execution-detail.ts`, `sso.ts`); older ones keep it (`login.component.ts`) |
| Component selector prefix | ESLint allows `app` and `hermes` (kebab-case) | Both prefixes occur: `app-*` and `hermes-*` |
| Directive selector | prefix `app` or `has` | `[hasRole]`, `[appToast]` |
| Attribute selectors | five loader/toast components are allowed attribute selectors | `[appConfigPanel]`, `[appDatasetRail]`, `[appExcelGrid]`, `[appSchemaTree]`, `[appToast]` |
| Observables | `$` suffix | Used in `SourcesApiService` (`workbook$()`, `mlJobs$()`) and `AuditApiService`; **not** in `Api` (`listControls()`) |
| Forms | `ReactiveFormsModule` | Mixed: wizard actions step and some others use `FormsModule` |
| HTTP | via a service, never direct `HttpClient` in components | Exceptions in `step-logic.component.ts` and `sso.ts` (see section 13) |
| Change detection | `OnPush` | Most components; several exceptions (section 13) |
| Language of code comments and commit messages | French | Observed |

---

## 4. Routing and navigation

Source: `src/app/app.routes.ts`. Router features set in `src/app/app.config.ts`: `withComponentInputBinding()` (route params become component inputs) and `withInMemoryScrolling({ scrollPositionRestoration: 'enabled', anchorScrolling: 'enabled' })`. Page titles come from `HermesTitleStrategy` (suffix ` · Hermes`).

### 4.1 Route table

Guard column: `AuthGuard` = `src/app/services/auth-guard.ts`; `mlAdminGuard` = `src/app/features/categorization-ml/ml-admin.guard.ts`. Children inherit the shell's `AuthGuard` (`canActivate` is on the parent).

| Path | Component | Guard(s) | Lazy | Description |
|---|---|---|---|---|
| `/login` | `LoginComponent` | none | no | Sign-in page; shows an error banner when `?error=unauthorized` |
| `/sso` | `Sso` (`components/sso/sso.ts`) | none | no | Landing page after the back-end OIDC callback; checks `/me`, then offers to resume or discard saved drafts |
| `` (shell) | `HomeComponent` | `AuthGuard` with `data.roles` | no | Layout with sidebar, topbar, `<router-outlet>` |
| `/admin/categorization-ml` | `CategorizationMlAdminComponent` | `mlAdminGuard` | yes | ML categorization admin console (admin role) |
| `/admin/user-profiles` | `UserProfilesAdminComponent` | `mlAdminGuard` | yes | CC&C / DATR profile administration. Reuses the ML admin guard. |
| `/` (child `''`) | `HomeDashboardComponent` | (shell) | yes | Dashboard: manager overview or controller workboard depending on `ViewModeService` |
| `/charger-donnees` | `LoaderPageComponent` | `mlAdminGuard` | yes | Data loader (Excel / SQLite), admin role |
| `/parametres` | `ControleCreationComponent` | `mlAdminGuard` | yes | Control-creation wizard, admin role |
| `/executions` | `ExecutionsList` | (shell) | yes | Execution list. `title: 'Exécutions'` |
| `/executions/:runId/audit` | `ExecutionAuditComponent` | (shell) | yes | Audit page. Declared **before** `executions/:runId` so it wins. `title: "Audit d'exécution"` |
| `/executions/:runId` | `ExecutionDetail` | (shell) | yes | Execution detail with polling. `title: "Détail d'exécution"` |
| `/controls` | `ControlsList` | (shell) | yes | Control card grid. `title: 'Contrôles'` |
| `/controls/:controlId` | redirect | (shell) | n/a | `pathMatch: 'full'`, `redirectTo: 'controls/:controlId/synthese'` |
| `/controls/:controlId/:tab` | `ControlDetail` | (shell) | yes | Control detail, tab in the URL |
| `/controls/:controlId/:period/:tab` | `ControlDetail` | (shell) | yes | Same, with a period segment |
| `/analytics` | `AnalyticsPage` | (shell) | yes | Trends & analytics. `title: 'Trends & Analytics'` |
| `/404` | `NotFoundComponent` | (shell) | yes | Dedicated 404 page |
| `/not-found` | redirect to `404` | (shell) | n/a | Alias |
| `/controle` | redirect to `controls` | none | n/a | Legacy path |
| `**` | redirect to `404` | none | n/a | Fallback for any URL no earlier route matches. The redirect target `404` then matches the shell's `404` child, so the page renders inside the shell (and therefore behind `AuthGuard`). |

Role data on the shell: `AUTHENTICATED_ROLES = [environment.ADMIN, environment.USER, environment.USER_MANAGER, 'controller', 'manager', 'admin']`.

Notes:

- `AuthGuard` navigates to `/forbidden` when roles do not match (`auth-guard.ts:35`). **No `/forbidden` route exists**; the navigation falls through to the `**` redirect to `404`.
- `controls-list.html:21` links to `/atelier`, which has **no route** either (it also resolves to 404).
- `/forbidden` and `/atelier` are listed as defects in section 13.

### 4.2 `:tab` values accepted by `ControlDetail`

From `TAB_ROUTE_MAP` in `features/controls/control-detail/control-detail.ts` (case-insensitive, also applied to the `?tab=` query parameter):

| URL segment(s) | Internal tab |
|---|---|
| `synthese`, `main` | `main` |
| `resultats`, `results` | `results` |
| `jugements`, `dispositions` | `dispositions` |
| `planning` | `planning` |
| `pieces`, `evidence` | `evidence` |
| `regles`, `rules` | `rules` |
| `versions` | `versions` |
| `occurrences` | `occurrences` |
| `journal`, `history` | `history` |
| `run` | `run` |
| `control-space` | `control-space` |
| `ia-assistant` | `ia-assistant` |

Extra query parameters read by `ControlDetail`: `?tab=`, `?launch=1` (opens the launch drawer), `?assistant=1`. The component's default tab is `results`.

### 4.3 Layout structure

`AppComponent` (`app.component.html`) renders `<router-outlet />` only while the session state is not `locking`, `locked` or `reauthenticating`, plus the toast host (`#toast`, `appToast`) and `<app-session-lock-overlay />`.

`HomeComponent` (`home/home.component.html`) is the shell:

```
┌─ shell ────────────────────────────────────────────────────────┐
│ sidebar (collapsible)         │ main                           │
│  brand (mark + "Hermes"/"LOD 1.2")│ topbar                     │
│  toggle button                │  breadcrumb | [search on /controls]│
│  nav groups                   │  role-switch | period-selector │
│  [Team (manager/admin)]       │  language-switcher | bell btn  │
│  [User profiles (ML admin)]   │ canvas: <router-outlet>        │
│  user block + logout          │                                │
└────────────────────────────────────────────────────────────────┘
```

### 4.4 Navigation menu

From `navGroups` in `home/home.component.ts` (labels are i18n keys):

| Group (`HOME.GROUPS.*`) | Entry (`HOME.NAV.*`) | Route |
|---|---|---|
| `WORK` | `DASHBOARD` | `/` |
| `CONTROLS` | `CONTROLS` | `/controls` |
| `CONTROLS` | `RECENT_EXECUTIONS` | `/executions` |
| `ANALYSIS` | `ANALYTICS` | `/analytics` |
| `ANALYSIS` | `REPORTS` | `/analytics` (same target as `ANALYTICS`) |
| `ADMIN` | `SETTINGS` | `/parametres` |

Additional sidebar items in the template:

- A **Team** button (group title `ROLES.TEAM`) guarded by `*hasRole="['manager','admin']"`. It is a `<button>` **without a click handler or route**.
- A **User profiles** link to `/admin/user-profiles`, shown when `isMlAdmin()` (current user's `role === 'admin'`).
- `/admin/categorization-ml` has **no menu entry** (only reachable by URL).
- `/charger-donnees` has **no menu entry** either; it is reached from the breadcrumb path or by URL. `BreadcrumbService` renders it under "Paramètres".

Other navigation facts:

- The sidebar's collapsed state is persisted (`LocalStorage` key `sidebar-collapsed`).
- The topbar search box is shown only on `/controls*` and is bound to `ControlsSearchService.query`.
- The notification bell button has no handler (`aria-label="Notifications"` only).
- `navKeys`, `navIcons`, `active` and `select()` in `HomeComponent` are leftovers not used by the template.

<!-- OCR GAP: lines 316-317 not visible in any photo -->

[?] it with `isInternalUrl()`.

---

## 5. Components and pages

All paths are under `src/app/`. "OnPush" and "standalone" are stated only where the code shows them. In Angular 21 components are standalone by default, so a component without `standalone: true` is still standalone. Inventory (measured by counting `@Component(`, `@Pipe(`, `@Directive(`, `@Injectable(` in non-spec `.ts` files under `src/app`): **80 components, 4 pipes, 1 directive, 28 injectables**.

### 5.1 Application shell and entry pages

| Component | Selector | File | Purpose and notable behavior |
|---|---|---|---|
| `AppComponent` | `app-root` | `app.component.ts` | Root. Starts `SessionCoordinator.start()` in the constructor. Hides the outlet while the session is locking/locked/reauthenticating. Hosts toast and lock overlay. OnPush. |
| `HomeComponent` | `app-home` | `home/home.component.ts` | Shell (see 4.3). Signals: `isCollapsed`, `isSettingsRoute`, `isControleRoute`, `isAnalyticsRoute`. Methods: `toggle()`, `logout()`, `getInitials()`, `getFirstName()`. Injects `AuthService`, `Authenticate`, `TranslateService`, `Router`, `LocalStorage`, `ControlsSearchService`. OnPush. |
| `HomeDashboardComponent` | `app-home-dashboard` | `home/home-dashboard.component.ts` | Inline template: shows `ManagerOverviewComponent` when `ViewModeService.mode() === 'manager'`, else `ControllerWorkboardComponent`. |
| `LoginComponent` | `app-login` | `login/login.component.ts` | Single "Connect" button (`onSso()`: 200 ms delay then `Authenticate.login()`, which sets `window.location.href = {apiUrl}/login`). Reads `?error=unauthorized` to show a banner. Animated background (`app-particle-field`). Not OnPush. |
| `Sso` | `app-sso` | `components/sso/sso.ts` | Post-login landing. Calls `/me`, stores user info, checks role, then `GET /session/drafts`. If drafts exist, lists them with Resume / Discard / Discard all / Continue; otherwise navigates to the return URL. Uses `HttpClient` directly. OnPush. |
| `NotFoundComponent` | `app-not-found` | `not-found/not-found.component.ts` | Uses `hermes-empty-state` with links to `/` and `/controls`. OnPush. |

### 5.2 Dashboard (`features/dashboard/`)

| Component | Selector | Purpose | Inputs / outputs | Services | HTTP |
|---|---|---|---|---|---|
| `ControllerWorkboardComponent` (`controller-workboard/`) | `app-controller-workboard` | "My controls" board: 4 KPI tiles (`assigned`, `ko_to_judge`, `due_48h`, `runs_30d`), tabs Today / All / My anomalies, table with status pill and one action button per row. `onAction(row)` navigates to `/executions/:run_id#dispositions` (judge), `/controls/:id` (run/rerun) or the execution. An `effect` on `PeriodService.period()` reloads data. | none | `DashboardApiService`, `PeriodService`, `Authenticate`, `Router` | `GET /dashboard/controller` |
| `ManagerOverviewComponent` (`manager-overview/`) | `app-manager-overview` | Closing overview: 6 KPIs, segmented progress bar, milestones, alerts, team load, filterable table. `exportExcel()` opens a raw URL `/api/dashboard/manager?period=...` in a new window (returns JSON, not a file). | none | `DashboardApiService`, `PeriodService`, `Router` | `GET /dashboard/manager` |
| `DashboardStatusPillComponent` | `app-dashboard-status-pill` | Colored pill. Input `status = input.required<DashboardStatus>()` where `DashboardStatus` is ``'to_judge'\|'late'\|'to_run'\|'in_progress'\|'blocked'\|'done'``. | `status` | none | none |

### 5.3 Controls (`features/controls/`)

| Component | Selector | Purpose and notable behavior |
|---|---|---|
| `ControlsList` (`controls-list/controls-list.ts`) | `hermes-controls-list` | Card grid: search, sort (`label` / `versions` / `last_execution`), pagination (`PAGE_SIZE = 12`). State is mirrored in the URL (`q`, `sort`, `page`) and restored on back/forward. Uses `Api.listControls()`. Not OnPush. |
| `ControlsSearchService` | n/a | `query = signal('')`, `reset()`. Shared between the topbar input and the list. |
| `ControlDetail` (`control-detail/control-detail.ts`, 2,034 lines) | `hermes-control-detail` | Full control screen. Inputs: `controlId = input.required<string>()`, `tabParam = input<string>(…, { alias: 'tab' })`. Component-level provider `ControlDetailStore`. Registers a session draft `control-detail` (schemaVersion 1: controlId, tab, selection, controlDate, ruleToggles, selectedVersion). Not OnPush. |
| `ControlDetailStore` | n/a | `@Injectable()` scoped to `ControlDetail`. Holds rule-activity preview state (`previewState`: `idle`, `loading`, `success`, `error`, `unavailable`, `stale`) and mirrors many component methods. Exports narrow `Tab` type. |
| `ControlPlanningComponent` | `hermes-control-planning` | Edit risk level (`bas`, `moyen`, `élevé`, `critique`) and planning steps with sub-views Gantt (default) / List / Calendar. `save()` calls `Api.updatePlanning` with `make_champion: true`. CSV export (UTF-8 BOM). Input `control`, output `saved`. OnPush. |
| `GanttViewComponent`, `CalendarViewComponent`, `ListViewComponent` | `hermes-gantt-view`, `hermes-calendar-view`, `hermes-list-view` | Planning visualisations. Gantt is HTML/CSS with percentage widths. Calendar is a 6-week grid. List has inline add/edit/reorder/delete. |
| `ControlHistory` (`history/history.ts`) | `hermes-control-history` | Cursor-paginated audit journal via `Api.getHistory`. Shown only for `section_setting`. |
| `SectionSettingResults` | `hermes-section-setting-results` | Server-paginated explorer of section-setting run results: KPIs, group tabs, view sub-tabs, search, per-column filters, sort, expandable rule diagnostics. Input `runId`. Uses `Api.getSectionSettingMeta` and `getSectionSettingData`. |

**`ControlDetail` tab bar** (`control-detail.html`): Main, Results, Dispositions (with count), Planning, Evidence (with file count), a "Configuration" dropdown (Rules, Versions) and a "Historique" dropdown (Occurrences, and Journal for `section_setting`). `run` opens the launch form; `control-space` embeds `hermes-executions-list [scopedControlId]`; `ia-assistant` has no button.

**Template highlights**: launch drawer (`<aside role="dialog" aria-modal>`) with a rules-source `<select>` (categorization control), control-date input, one upload zone per source (accepted by the back end: `.xlsx .xlsm .xlsb .csv .dset`), `app-mapping-correction-panel`, dry-run and launch buttons; evidence upload with drag-drop (`.xlsx .xlsm .csv .pdf`); versions table with compare/diff; rules tab with judgement-rule table and categorization rules panel; `hermes-execution-chat` floating button.

**Special-cased control ids** (hard-coded in the component): `section_setting`, `manual_entries_categorization`, and ids containing `manual_entries` or starting with `ME-`.

### 5.4 Executions (`features/executions/`)

| Component | Selector | Purpose and notable behavior | HTTP (via `Api`) |
|---|---|---|---|
| `ExecutionsList` | `hermes-executions-list` | Filterable table (control, status, from/to date). Polls every 2000 ms while any listed run is not `succeeded`/`failed`. Row actions: open, rerun (terminal runs only), delete (after `confirm()`; 409 shows a "running" error). Input `scopedControlId`. | `listControls`, `listExecutions` (limit 100), `deleteExecution` |
| `ExecutionDetail` | `hermes-execution-detail` | One run. Polls `getExecution` every 2000 ms until terminal, then loads rows, artifacts and summaries. Failure card with contradictory-mapping handling. Hosts `hermes-rows-grid`, `hermes-disposition-panel`, `hermes-evaluation-panel`, `hermes-execution-chat`, `app-rerun-confirmation`. Input `runId`. | `getExecution`, `listArtifacts`, `getRulesSummary`, `getSectionsSummary`, `listRows`, `getRowAuditDetail` |
| `RerunConfirmation` | `app-rerun-confirmation` | Modal: fetch rerun context, pick per-source action (reuse / remove / replace by upload), validate, submit with an idempotency key (`crypto.randomUUID()`). Special flow for `manual_entries_categorization` (rules source mapping or inline, manifest). Input `runId`, output `closed`. | `getRerunContext`, `uploadInput`, `uploadInputChunked` (>5 MiB), `validateSource`, `dryRun`, `rerunExecution` |
| `HaltCard` (`execution-detail/halt-card.ts`) | `hermes-halt-card` | The decision a fused run (enrichment then categorization in one execution) waits for while it is `halted`. Inputs `runId`, `ko`, `reason` (`ko`: coherence KO to accept or fix; `choice`: no KO, only the steps to choose), `available` (steps that can be chosen). `ko`: two options, one at a time, each naming the brick it runs: "fix and rerun the enrichment" (chosen first, holds the primary button) or "start the categorization with N KO"; choosing to continue shows what it means, the six steps as a list of switches with a short hint each, the order they will be played in, and the confirmation button (nothing is sent before it). `choice`: the six steps as tiles with their full hint, the order played, and one primary button that starts the categorization. Steps are checkboxes with `role="switch"` (pass 1 on and locked, the others off, an unavailable step disabled with its reason). A refusal of the server is shown where the user stands, their steps still chosen. Outputs `rerun`, `continued`. Projects nothing. | `FusedRunApi.continue(runId, steps)` |
| `HaltVerdict` (`execution-detail/halt-verdict.component.ts`) | `hermes-halt-verdict` | Verdict of a halted fused run, above everything else: the phases of the run (finished ones with their duration, the next one waiting for the user), one sentence (N entries block the categorization / a check to review blocks it / N entries are ready), and the enriched entries split between ready and blocked as a bar with its legend, plus the number of checks to review. Inputs `reason`, `ko`, `rows`, `review` (a count of checks, not of entries), `phases` (`phaseGroups`). No bar when the run does not say how many entries it enriched. | none |
| `CoherenceChecks` (`execution-detail/coherence-checks.component.ts`) | `hermes-coherence-checks` | Table of the declared coherence checks that found entries: label, "impacting KO" or "to review", entries, what to do; the causes of a check open under it (`hermes-anomaly-origins`). A key without its own texts is shown as is, with the general advice of its status. Inputs `checks`, `origins`, `moreHref`. Optional `rules` (rules of the control that judged the entries of a check KO, by check key), named under the check with their KO count; `ruleRows` is emitted when one is clicked. | none |
| `FilterReportTable` (`execution-detail/filter-report.component.ts`) | `hermes-filter-report` | What each perimeter filter removed, from the dropped file to the remaining entries (enrichment filters, then those of the categorization once it ran). Input `report`. Shown in the halt card, in the results of a finished fused run and on the audit page. | none |
| `CategorizationSteps` (`execution-detail/categorization-steps.component.ts`) | `hermes-categorization-steps` | The six categorization steps, played or not, who chose and when, and what became of the proposals of pass 2 (kept, replaced by which step). Inputs `steps`, `byName`, `at`, `pass2`. | none |
| `RowsGrid` | `hermes-rows-grid` | Paginated/sortable/filterable grid (page size 200; 100 in server/evaluation mode). Compact mode for manual entries. Cross-page selection. In `evaluationMode`: server filters, bulk edit, bulk DATR decision, bulk-by-filter. Inputs `runId`, `judgedRows`, `identityColumns`, `isManualEntries`, `evaluationMode`; outputs `judgeRow`, `evaluateRow`, `bulkJudge`, `evaluationsChanged`. | `AuditApiService.getAuditData$`; `listCategorizationProcessedRows`, `getCategorizationEvaluationOperators`, `getCategorizationAnalysis`, `decideCategorizationRows`, `bulkCategorizationEvaluations` |

Categorization evaluation components (`features/executions/categorization-evaluations/`):

| Component | Selector | Purpose |
|---|---|---|
| `EvaluationView` | `hermes-categorization-evaluations` | Run-level view: server KPIs, filters, paginated list, bulk selection, analysis close/reopen (reason required), Excel export, Excel import with preview (single `.xlsx`, max 64 MiB) then commit. |
| `EvaluationPanel` | `hermes-evaluation-panel` | Side panel "analyse an entry". Loads five resources in parallel; role-based PATCH; 409 conflict diff with reapply/use-saved; discard confirmation; `cdkTrapFocus`. |
| `EvaluationFiltersBar` | `hermes-evaluation-filters` | Presentation-only filter bar (origins AI/RULE/Q1/ML, operator, "my lines", status, modified). |
| `EvaluationBulk` | `hermes-evaluation-bulk` | Selection bar + bulk form. Exports `MAX_BULK_TARGETS = 100`. |
| `BulkByFilter` | `hermes-bulk-by-filter` | Edit/decide all rows matching current filters through a server job polled every 1000 ms. Explicit confirmation above `CONFIRM_THRESHOLD = 500`. |
| `TaxonomyFields` | `hermes-taxonomy-fields` | Macro/submacro as dropdowns when the taxonomy loads, free text with datalist otherwise. |
| `FullExport` | `hermes-full-export` | Unlimited Excel export via server job. **Imported but not rendered**: its usage in `evaluation-view.html` is commented out (`evaluation-view.html:68`). |
| `categorization-evaluation-logic.ts` | n/a (pure functions) | Mirrors back-end validation and workflow rules (`validateDraft`, `buildPatch`, `workflowRights`, `canCloseAnalysis`, …). The server remains authoritative. |

**Fused run on the execution page (ticket NXHMD75-3185, 2026-12-23).** Pure readers of `transform_metrics`, no HTTP: `execution-detail/fused-run.ts` (phase, counts, `phaseGroups`: the workflow is shown as three phases, Loading / Enrichment / Categorization, the reading of the dropped files being lifted out of the enrichment) and `execution-detail/fused-gate.ts` (`fusedGate` from `fusion.gate`, `chosenSteps` from `fusion.steps`, `coherenceChecks` and `filterReport` from the enrichment metrics and `campaign_summary.filters`, `runPass2`). `reviewOrigins` (`anomaly-origins.ts`) gives the causes of the checks to review, and `causesByFile` groups by file the causes of the KO rules and of the checks to review alike: the "by file / by check" switch sits beside the "what to fix" title (inside the folded band of the checks to review when the run stopped with no KO), is shown as soon as there is a cause, and in the file view a cause that only explains checks to review is marked "not blocking" (`review`), never one a KO rule explains too. Each phase of the frieze shows its duration once finished (`StepGroup.durationS`: first step started to last step ended, so the wait at the gate belongs to no phase). The back names the step that replaced a pass-2 proposal by its origin in upper case (`Q1`, `ML`, `AI`): `hermes-categorization-steps` maps it to the step label and shows an unknown origin as is. A cause's `owner` comes from the back's `actor` (`business` / `pipeline` -> team / `review` -> check), with the previous cause-code sets as fallback for older runs. Texts: `EXECUTIONS.FUSED.*`, `EXECUTIONS.CHECKS.*`, `EXECUTIONS.FILTERS.*`, `AUDIT.STEP_CHOICE.*`. Mock: `01M9FUSED001` (halted on KO), `01M9FUSED003` (halted for the choice alone), `01M9FUSED002` (resumed, finished).

**Halted fused run: the screen read in three steps (2026-12-23).** Verdict, then what to fix beside the decision, then the details folded. `hermes-halt-verdict` comes first. On KO the page is two columns (`.halt-layout.split`): on the left "what to fix", on the right `hermes-halt-card`, sticky and scrolling on its own on a short screen. The left column lists the blocking causes by file by default (`originsView` now returns `file` unless the user chose `check`; the choice is still kept in the browser): `splitCauses` (`anomaly-origins.ts`) separates the causes that block from those that only explain checks to review, each `hermes-origins-by-file` row leads with its count (`hermes-anomaly-origins` `prominent`), and the declared blocking checks stay in view as chips with their counts (`checkLabel`, an unknown key shown as is). A blocking check the run ties to no file (`withoutCause`) is named under the files, with what to do and the rule that judged it, so it never disappears with the view. By check, the same column shows one list: the table of the checks with, under each, its causes (`blockingOrigins`, the mirror of `reviewOrigins`) and the rule of the control that judged its entries KO (`rulesByCheck` in `fused-gate.ts` attaches a rule to every check that reads one of its columns; a click on the rule opens its rows). A declared check and such a rule are the same entries under two names: they used to be two lists with the same counts. Only the KO rules no check accounts for are listed after it ("other rules with KO"); a run that declares no check keeps the list of its KO rules. Checks to review are in a folded band (`#to-review`): the table of those checks, their causes under each check or by file according to the view. The filter report is folded the same way (`#halt-filters`), its summary line saying from how many entries to how many. With no KO (`choice`) the decision takes the width above the folded details. While the run waits at its gate the Pipeline card is not drawn: the verdict already shows the phases and their durations, and the card comes back as soon as the run is resumed. Texts: `EXECUTIONS.VERDICT.*`, `EXECUTIONS.FIX.*`, `EXECUTIONS.FUSED.STEP_BRIEF.*`. Wording: a KO that can change the perimeter or the category is called "impacting" ("KO impactant"), not "blocking": the user can always start the categorization with it; a check to review has "no impact".

### 5.5 Disposition and audit dossier (`features/disposition/`)

| Component | Selector | Purpose |
|---|---|---|
| `DispositionPanel` | `hermes-disposition-panel` | Modal side panel: evidence dossier and judgement form (accepted / rejected / to_follow, reason, author) for one or several anomaly rows. `submit()` does a `forkJoin` of `Api.judge` per eligible row; already-judged rows are skipped; partial failure and 409 handled. Registers a session draft `disposition`. Outputs `judged`, `completed`, `closed`. |
| `CategorizationDossier` | `app-categorization-dossier` | Decision dossier with 3 tabs (summary, proofs, technical), stage timeline, final proof. Inputs `dossier`, `row`, `loading`, `error`; outputs `reload`, `page`. Pure presentation; no HTTP. |
| `AuditEvidence` | `app-audit-evidence` | Collapsible `<details>` showing evidence records as pretty-printed JSON (never rendered as HTML). |
| `buildDecisionView` | n/a (function) | Builds the decision view from the recorded `RowAuditDetail`. |

### 5.6 Execution audit (`execution-audit/`)

`ExecutionAuditComponent` (`app-execution-audit`) reads `runId` from the route snapshot and calls `AuditApiService.getAuditSummary$`. It composes:

| Sub-component | Selector | Purpose |
|---|---|---|
| `AuditTimelineComponent` | `app-audit-timeline` | 4-node pipeline timeline (data_ingestion, data_transformation, process_control, action) with durations |
| `ExecutionManifestComponent` | `app-execution-manifest` | Execution manifest (schema_version 1 only): rules source, inputs with SHA, effective rules, deviations. Private path fields are filtered out. |
| `AuditRulesPanelComponent` | `app-audit-rules-panel` | Expandable rule list; KO rules open by default. Operator labels are hard-coded French. |
| `AuditVolumetryComponent` | `app-audit-volumetry` | Total / FDI / non-FDI row counts |
| `AuditStepChoiceComponent` | `app-audit-step-choice` | Fused run: the categorization steps chosen at its gate (who, when, outcome of pass 2) and the filter report; draws nothing for a run that has neither. Reuses `hermes-categorization-steps` and `hermes-filter-report`. |
| `AuditFunnelComponent` | `app-audit-funnel` | Campaign funnel steps, checks, Q1 section, origins table |
| `AuditCoverageComponent` | `app-audit-coverage` | Coverage bars (macro, submacro, pair) |
| `AuditBlockersComponent` | `app-audit-blockers` | Non-OK rows by reason (6 reasons) |
| `AuditAiDetailComponent` | `app-audit-ai-detail` | AI arbitration counters, confidence, model, batches |
| `AuditRuleActivityComponent` | `app-audit-rule-activity` | Sortable rule activity table and overlap pairs |
| `AuditDataPreviewComponent` | `app-audit-data-preview` | Paginated (100) preview of `processed` / `transformed` / `raw` stages |

### 5.7 Control creation wizard (`controle-creation/`)

`ControleCreationComponent` (`app-controle-creation`) hosts a stepper and **4 steps**, not 5 (the template switches on 0..3):

| Index | Step component | Content |
|---|---|---|
| 0 | `StepNamingComponent` | Reactive form: name, code (`^[A-Z]{2,6}-[A-Z0-9]{3,10}$`), controlId (`^[a-z][a-z0-9_]*$`), description, family, criticality, frequency, owner. Auto-generates code and id from the name. |
| 1 | `StepIngestionComponent` | Embeds `<app-loader-page />`; an `effect` converts loaded datasets into wizard sources. |
| 2 | `StepLogicComponent` | Business spec text area; "Generate" posts to `/ai/sql-gen`; editable SQL; identity-column toggles. |
| 3 | `StepActionsComponent` | 5 action types (`email`, `ticket`, `pdf_report`, `webhook`, `block`) plus scheduling. |

`StepRulesComponent` (`app-step-rules`) and `StepTransformationComponent` (`app-step-transformation`) exist but are **not used by any template** (referenced only by their own specs).

`create()` serialises with `toControlJson()` and calls `Api.createControl()`; on success: `service.reset()`, `SessionCoordinator.clearDraft('control-creation')`, navigate to `/controls`. A draft handler `control-creation` is registered (`validate` is weak: object check only).

### 5.8 Data loader (`loader/`)

| Component | Selector | Purpose |
|---|---|---|
| `LoaderPageComponent` | `app-loader-page` | Excel upload (multi-file batch), SQLite upload, SQL editor, reusable dataset descriptors, consolidate-all. Logic delegated to `DatasetStoreService`. Two `[innerHTML]` bindings, both on translated strings (`LOADER.LEAD`, `LOADER.SAVE_AS_REUSABLE`). |
| `ConfigPanelComponent` | `[appConfigPanel]` | Preview + column-mapping panel for a pending dataset (`kind`: `excel` or `db`). |
| `DatasetRailComponent` | `[appDatasetRail]` | Cards of validated datasets with edit/delete. |
| `ExcelGridComponent` | `[appExcelGrid]` | Excel-like grid with drag selection and keyboard navigation; cell text is interpolated, not injected as HTML. |
| `SchemaTreeComponent` | `[appSchemaTree]` | Filterable SQLite schema tree; click inserts a name into the SQL editor. |

### 5.9 Analytics (`features/analytics/`)

`AnalyticsPage` (`hermes-analytics-page`): period presets (7d/30d/90d/custom), grouping (`all` / `control` / `execution`), KPI cards, OK/KO/Pending evolution chart, `section_setting` reporting charts (by Service, by Cartography/Localization), and a side-by-side comparison of two runs. Calls `Api.listControls`, `Api.listExecutions` (pages of 200), `Api.getSectionSettingReporting`.

Charts are hand-rolled inline SVG: `AnalyticsChart` (line/area, 800×300), `AnalyticsBarChart` (horizontal bars), `AnalyticsComparisonChart` (grouped bars; series colors `#7a35b0` and `#3b82f6`), `AnalyticsDonut` (stroke-dash circles), `AnalyticsKpiCard` (800 ms count-up with `requestAnimationFrame`). Some labels use hard-coded French month names (`MONTHS_FR`).

### 5.10 Admin

| Component | Selector | Purpose | HTTP |
|---|---|---|---|
| `CategorizationMlAdminComponent` | `app-categorization-ml-admin` | ML admin console: dataset import (full / campaign attestations / labels) with preview and confirmation, training jobs (polled every 3000 ms), models, JSON comparison, deployment (promote/rollback; modes `off`/`shadow`/`assist`), drift. Files must be `.json` and at most `ML_MAX_BYTES` (16 MiB). | `SourcesApiService.ml*$` |
| `UserProfilesAdminComponent` | `app-user-profiles-admin` | Grant/revoke CC&C and DATR profiles by e-mail. A failed load is never shown as an empty list. | `Api.listUserProfiles`, `grantUserProfile`, `revokeUserProfile` |

### 5.11 Shared components (`shared/`)

| Component / pipe | Selector / name | Purpose | OnPush |
|---|---|---|---|
| `AssistantPanelComponent` | `app-assistant-panel` | Global AI assistant in a `<dialog>`: conversations, control search and selection, operation prepare/confirm/execute with input upload, chat turns with polling and recovery. Uses `sessionStorage` for the active turn id and an idempotency key. | yes |
| `ExecutionChat` | `hermes-execution-chat` | Side overlay or embedded chat about an execution. Persisted conversations, history grouped by period, model picker, regenerate, copy, delete, optional audit mode for `manual_entries_categorization` v001. Renders messages with `[innerHTML]="msg.content \| markdown"`. | no |
| `RuleSuggestionChat` | `hermes-rule-suggestion-chat` | Upload a document, chat to refine AI rule suggestions, create a new control version. | no |
| `MappingCorrectionPanel` | `app-mapping-correction-panel` | Diagnose invalid mapping formulas, AI explanations/suggestions (batches of 5), edit in a `<dialog>`, publish a corrected copy. In-memory drafts in `MappingDraftStore`. | yes |
| `CategorizationRulesPanel` | `hermes-categorization-rules-panel` | List of the categorization rules (the draft when there is one). The Conditions column reads each rule as the builder says it (`conditionsText`: operators and logic in the UI language), its logical expression as tooltip; the conditions sit in a block inside their cell, never a flex cell (it would stop short of its row and draw the row line too high). A free search (number, categories, conditions and the text shown) and one filter per column, opened from a funnel in its header in the format of the results table (`RuleColumnFilterPanel` in a `popover`): several values ticked with the rules counted per value among the rules the other filters keep, or all but the ticked ones (macro, sub-macro, status); a text contained (conditions); a range (number, hits; a rule that was not counted has no hits). Active filters show as chips above the table (a chip reopens its filter, its cross removes it) and one button clears everything; a filter forgets a value the rules no longer have. Pure logic in `rules-filter.ts` (`filterRules`, `valueCounts`, `prunedFilters`). The headers do not sort; columns the user may hide, remembered per control (`hermes.rules-columns.<control>`); selection of several rules shown and batch enable / disable / delete (nothing stays checked once the draft is saved or given up); hits of a chosen run (`runs`, `previewRequested {rules, runId}`); marks on the rows the draft added or changed and on the rules of the second pass; export of the filtered rules (`exportRequested`, off while a draft waits). Nothing is saved here: the parent keeps the draft and performs the API calls. | yes |
| `RuleBuilderDialog` | `hermes-rule-builder-dialog` | Window of one rule, a native modal `<dialog>` (`showModal()`: the glass card of the page neither clips nor offsets it; specs use `native-dialog.testing.ts`, the unit-test DOM has no `showModal`): conditions built line by line (column, operator, value) in groups "all / at least one / none" nested at will, optional transformation of the column (first / last characters, length, position), macro and optional sub-macro (none = rule of the second pass), the rule read back as a sentence, and a folded Advanced zone (logical expression read-only, JSON of the rule kept in step with the builder). A new rule takes the smallest free number. A rule validated without a change is given back untouched; an imported rule that is edited loses the trees of its formulas (the engine would evaluate them instead of the conditions); a rule with conditions of its own for the macro or the sub-macro is shown and edited as JSON only. Pure logic: `core/rule-builder.ts`, `core/rule-sentence.ts`. | yes |
| `RuleColumnFilterPanel` | `hermes-rule-column-filter` | Filter of one column of the rules list: the markup, the words (`EXECUTIONS.EXPLORER.*`) and the look of the results table's `ColumnFilter`, fed with the rules already on the page instead of a request per column. Presentational: emits the filter to apply, or null. | yes |
| `RuleGroupEditor` | `hermes-rule-group-editor` | One group of the builder, recursive. Number comparisons are only offered on a length or a position: columns are read as text and the engine converts nothing. | yes |
| `SessionLockOverlayComponent` | `app-session-lock-overlay` | `role="dialog" aria-modal` overlay for warning/locking/locked states with Tab focus trap. Strings are hard-coded French. | yes |
| `BreadcrumbComponent` + `BreadcrumbService` | `app-breadcrumb` | Crumbs derived from the URL; labels hard-coded French. | no |
| `PeriodSelectorComponent` | `app-period-selector` | Month dropdown (12 previous months). Label hard-coded French. | yes |
| `RoleSwitchComponent` | `app-role-switch` | Controller / Manager toggle, shown only if `AuthService.canSwitchView()`. | yes |
| `LanguageSwitcherComponent` | `app-language-switcher` | FR/EN switch; persists `hermes-lang` in `localStorage`. | no |
| `ToastComponent` | `[appToast]` | Binds to `#toast` and `ToastService`. | yes |
| `SpinnerComponent` | `app-spinner` | Inline or overlay spinner. | yes |
| `StatusBadge` | `hermes-status-badge` | Status badge with icon. | no |
| `EmptyState` | `hermes-empty-state` | Empty message with projected content. | no |
| `NodeTimeline` | `hermes-node-timeline` | Linear 4-node progress timeline. | no |
| `HermesMarkComponent` | `app-hermes-mark` | Logo `<img src="logo_hermes.png">`, `@Input() size = 36`. | no |
| `ParticleFieldComponent` | `app-particle-field` | Canvas particle network (`requestAnimationFrame`). | no |
| `MarkdownPipe` | `markdown` | Markdown subset to HTML, then `bypassSecurityTrustHtml`. See section 7.6 for a security finding. | n/a |
| `FormatCellPipe`, `FormatLabelPipe`, `FormatSourcePipe` | `formatCell`, `formatLabel`, `formatSource` | i18n-aware display formatting (French locale for numbers). | n/a |
| `HasRoleDirective` | `[hasRole]` | Structural directive; shows content when `AuthService.role()` is in the given list. | n/a |

### 5.12 Pure helper modules in `core/`

| File | Purpose |
|---|---|
| `format.ts` | Date/duration/bytes/status formatting with hard-coded French labels (duplicates the i18n pipes) |
| `diff.ts` | Line diff (LCS; falls back to remove-all/add-all above 1,500 lines) for version comparison |
| `chat-context.ts` | Serialises page context (execution, rules, sections) into text for the LLM prompt |
| `categorization-expression.ts` | Validates and pretty-prints the categorization expression AST (recursion capped at depth 100) |
| `mapping-correction.ts` | Types and `summarizeMappingErrors()` for the mapping-correction API |
| `execution-rules-source.ts` | Removes the `mapping_categorization` source when the user chose inline rules for `manual_entries_categorization` |

### 5.13 Page title and link services

- `HermesTitleStrategy` (`core/hermes-title-strategy.ts`) sets `document.title` to `<title> · Hermes`, falling back to `LinkService.resolveTitleFromUrl()` and finally `Hermes`.
- `LinkService` (`core/link.service.ts`) maps static paths and dynamic prefixes (`/controls/...`, `/executions/...`) to i18n keys (`PAGE_TITLES.*`) with French fallbacks.

### 5.14 Components by area (measured)

| Area | Count | Notes |
|---|---|---|
| Root, shell, entry pages (`app.component`, `home`, `home-dashboard`, `login`, `sso`, `not-found`) | 6 | |
| `features/dashboard` | 3 | |
| `features/controls` | 8 | ControlsList, ControlDetail, ControlPlanning, Gantt, Calendar, List, History, SectionSettingResults |
| `features/executions` | 4 + 7 | ExecutionsList, ExecutionDetail, RerunConfirmation, RowsGrid + 7 under `categorization-evaluations/` |
| `features/disposition` | 3 | AuditEvidence, CategorizationDossier, DispositionPanel |
| `features/analytics` | 6 | |
| `features/categorization-ml`, `features/user-profiles` | 2 | |
| `execution-audit` | 11 | page + 9 panels + manifest |
| `controle-creation` | 8 | host, stepper, 6 steps (2 of them unused) |
| `loader` | 5 | |
| `shared` | 17 | |
| **Total** | **80** | Matches the grep count |

The 4 pipes are `FormatCellPipe`, `FormatLabelPipe`, `FormatSourcePipe`, `MarkdownPipe`; the directive is `HasRoleDirective`.

---

## 6. Services, state and business logic

All services are `@Injectable({ providedIn: 'root' })` unless stated. Observables are used for HTTP; UI state is held in signals. `BehaviorSubject`/`ReplaySubject` are banned by ESLint (`eslint.config.js`).

### 6.1 HTTP facades

| Service | File | Base URL | Notes |
|---|---|---|---|
| `Api` | `core/api.ts` | `API` constant resolved once at module load by `getApiUrl()` | 113 methods. "Le SEUL endroit du front qui parle HTTP pour les contrôles et exécutions" (header comment). Full catalog in section 9. |
| `SourcesApiService` | `core/api/sources-api.service.ts` | `environment.apiUrl` | Loader sources, descriptors, and all ML admin calls (`mlBase = {apiUrl}/admin/categorization-ml`). Adds `X-CSRF-Token` from the `hermes_csrf` cookie on ML writes (`mlCsrf()`). |
| `DashboardApiService` | `core/api/dashboard-api.service.ts` | `environment.apiUrl` | `getController`, `getManager`, `getMilestones`, `updateMilestone`. Declares the dashboard DTOs (`ControllerDashboardResponse`, `ManagerDashboardResponse`, `MilestoneItem`, …). |
| `AuditApiService` | `execution-audit/services/audit-api.service.ts` | `${apiUrl}/executions` | `getAuditSummary$(runId)`, `getAuditData$(runId, stage, { source?, limit?, offset? })`. |

`getApiUrl()` resolution order (`core/api.ts:83-97`): `window.HERMES_API_URL` (if defined) then `environment.apiUrl`; if both are empty and the host is `localhost`/`127.0.0.1` it returns the relative `/api`; otherwise it derives the back-end host by removing `-front` from the current hostname and keeping protocol and port, then appends `/api`.

`Api` helper behaviors worth knowing:

- `uploadInputChunked(file, sheet?, controlId?)`: 5 MiB chunks, sequential. Calls `POST /inputs/upload/init`, then `POST /inputs/upload/{id}/chunk?index=n` per chunk, then `POST /inputs/upload/{id}/complete`. The code comment says it works around an edge HAProxy that buffers whole bodies and resets large uploads.
- `getAssistantCapabilities()` stores `csrf_cookie_name` returned by the server; `assistantWriteOptions()` then sends `X-CSRF-Token` read from that cookie on assistant writes.
- Download helpers `artifactUrl()` and `exportExcelUrl()` only build URLs (used in `<a download>`); they perform no request.

### 6.2 Authentication and session services (`services/`)

| Service | File | Purpose, public API |
|---|---|---|
| `Authenticate` | `authenticate.ts` | Source of truth for the current user. Signals `currentUser`, `fullname`, `isLoggedIn`. `login()` (redirect to `{apiUrl}/login`), `me<T>()` (`GET {apiUrl}/me`), `logout()` (clears state, `POST {apiUrl}/logout` with `X-CSRF-Token`, then redirects to `/login` in both success and error), `setUserInfo`, `getUser`, `clearUserInfo`, `isAuthorized`, `hasRoles(roles[])`. User info is mirrored in `localStorage` through `LocalStorage` (key `userInfo`). |
| `AuthService` | `auth.service.ts` | Role view of the user. Signals `role` (`'controller'\|'manager'\|'admin'`, default `controller`), `canSwitchView`, `profiles` (`'ccc'\|'datr'`), computeds `isCcc`, `isDatr`, `isSuperUser`. Calls `Authenticate.me()` in the constructor; falls back to deterministic mapping from role claim strings when the server omits `role`. `hasRole(Role[])`. |
| `ViewModeService` | `view-mode.service.ts` | Signal `mode: 'controller'\|'manager'`, persisted in `localStorage` key `hermes_view_mode`. Defaults to `manager` when the user can switch view, else `controller`. `setMode` refuses `manager` when `canSwitchView()` is false. `toggle()`. |
| `SessionCoordinator` | `session-coordinator.ts` | Idle lock, warning countdown, multi-tab leader election, token refresh, encrypted drafts. See 7.3. |
| `DraftRegistry` | `draft-registry.ts` | Registry of `DraftHandler`s (`type`, `schemaVersion`, `serialize`, `validate`, `restore`, `clear`, `isDirty`, optional `label`). `register()` returns an unregister function. `queueRestore()` restores immediately if the handler exists, otherwise holds the payload until the handler registers. Invalid or incompatible drafts are discarded with a toast. |
| `EncryptedDraftStore` | `encrypted-draft-store.ts` | IndexedDB store `hermes-drafts` (version 2), object store `envelopes`, indexes `draft_type` and `updated_at`. Methods `put`, `list` (drops expired entries), `delete`, `clear`. Quota errors are rethrown as `DRAFT_STORAGE_QUOTA_EXCEEDED`. |
| `DRAFT_ROUTES` / `getDraftRoute` | `draft-routes.ts` | Maps a draft type to the route to reopen: `control-creation` to `/parametres`, `dataset-store` to `/charger-donnees`, `control-detail` to `/controls/{controlId}/{tab or 'results'}`, `disposition` to `null` (not resumable). |
| `LocalStorage` | `local-storage.ts` | Thin wrapper that prefixes keys with `environment.secret + '-'`. Methods `set`, `get`, `remove`, `getKeyWithHeader`. |
| `navigation-url.ts` | | `saveReturnUrl`, `getReturnUrl`, `clearReturnUrl` (use `sessionStorage` key `hermes-return-url`), `isInternalUrl` (starts with a single `/`, no `//`, no `://`). |
| `UrlStateService` | `url-state.service.ts` | `getParam`, `getNumberParam`, `setParams` (merge query params; null/empty removes), `setLastControlsUrl`, `getLastControlsUrl`. |
| `PeriodService` | `period.service.ts` | Signal `period` (`YYYY-MM`, default = previous month), `period$` observable, `setPeriod`, `getLast12Months()` (labels in `fr-FR`). |
| `AlertService` | `alert.ts` | `openSnackbar(...)` only writes `console.warn`; contains a TODO (section 13). |
| `AuthGuard` | `auth-guard.ts` | Class guard, see 7.2. |
| `roleGuard(roles)` | `role-guard.ts` | Functional guard factory using `AuthService.hasRole`; redirects to `/` on failure. **Not referenced by any route** (grep of `app.routes.ts`). |

### 6.3 Cross-feature services (`core/`)

| Service / helper | File | Purpose |
|---|---|---|
| `ToastService` | `toast.service.ts` | `state` signal `{ message, ok, visible }`; `show(message, ok = false)` hides after 2,600 ms. |
| `Identity` | `identity.ts` | `author` computed = `Authenticate.fullname()`. Used as the default judge name. |
| `HermesTitleStrategy`, `LinkService` | see 5.13 | Titles. |

### 6.4 Feature services and stores

| Service | File | State and public methods |
|---|---|---|
| `ControleCreationService` | `controle-creation/services/controle-creation.service.ts` | State `signal<ControlDefinition>`; `currentStep`, `definition`, `allColumns`, `canAdvance`, `isStepValid` (steps 0-3; validity logic is written twice). Mutators: `updateNaming`, `addSource`, `setSources`, `removeSource`, `patchSource`, `setTransformation`, `addTransform`/`removeTransform`/`patchTransform`, `setIdentityColumns`, `setDefaultStatus`, `addRule`/`removeRule`/`patchRule`, `addAction`/`removeAction`/`patchAction`, `setScheduling`, `reset`, `restore(snapshot)` (`structuredClone`), `isDirty`, `toPayload`. Contains a hard-coded owners list (4 names) with a comment that it should come from `/api/users` later. No HTTP. |
| `DatasetStoreService` | `loader/services/dataset-store.service.ts` | Loader state: `source`, `workbook`, `detection`, `sheetName`, `selection`, `datasets`, `editingId`, `pending`, `datasetName`. `buildExcelPending`, `buildDbPending`, `commit()` (rejects duplicate names), `edit`, `remove`, `cancelPending`. Registers draft type `dataset-store` (schemaVersion 1); `serialize` keeps metadata only (rows excluded on purpose). |
| `SourceSelectionService` | `loader/services/source-selection.service.ts` | Switches between the demo source and real uploaded workbooks/databases; wraps `SourcesApiService`. |
| `RangeService` | `loader/services/range.service.ts` | Pure A1-range helpers (`parseRange`, `formatRange`, `colLetter`, `colIndex`, `slug`, `formatCell`). |
| `FilenamePatternService` | `loader/services/filename-pattern.service.ts` | `suggest(filename)` (digit runs become `*`), `matches(pattern, filename)` (glob, case-insensitive). |
| `ControlDetailStore` | see 5.3 | Component-scoped store. |
| `MappingDraftStore` | `shared/mapping-correction-panel/mapping-draft-store.ts` | In-memory only (`Map` of `Map`s). `read(key)`, `write(key, drafts)`. Lost on page reload. |
| `BreadcrumbService` | `shared/breadcrumb/breadcrumb.service.ts` | `crumbs` signal; `setCustomCrumbs`, `reset`. |
| `ControlsSearchService` | `features/controls/controls-search.service.ts` | `query` signal. |

### 6.5 Data flow summary

```mermaid
flowchart TD
    C["Component (signals)"] -->|calls| F["Api / SourcesApiService /<br/>DashboardApiService / AuditApiService"]
    F -->|HttpClient| I1["credentialsInterceptor<br/>withCredentials: true"]
    I1 --> I2["sessionInterceptor<br/>401 handling"]
    I2 --> B["hermes_back /api/*"]
    I2 -.->|401 on GET/HEAD| SC["SessionCoordinator.refresh$()"]
    I2 -.->|401 otherwise| LK["SessionCoordinator.lock()"]
    SC -->|POST /session/refresh| B
    LK -->|POST /session/lock + drafts/encrypt| B
    C -->|register| DR["DraftRegistry"]
    DR --> SC
    SC --> IDB[("IndexedDB hermes-drafts")]
    C -->|URL params| US["UrlStateService / Router"]
    C --> LS[("localStorage: lang, view mode, sidebar, userInfo, returnUrl")]
```

### 6.6 Models, interfaces and DTOs

| File | Content (groups) |
|---|---|
| `core/models.ts` (~1,500 lines) | Execution and run (`Execution`, `ExecutionStatus`, `ExecutionManifest`, `ExecutionFailureReport`, `Artifact`); rows, audit and disposition (`RowsPage`, `RowAuditDetail`, `Disposition`, `Judgment`, `JudgedRow`, `ProcessedRowsPage`, `RowAuditPath`); planning and controls (`ControlSummary`, `ControlDefinition`, `ControlRule`, `Planning`, `PlanningStep`, `RiskLevel`, `ControlVersionResponse`, `InputFile`, `DryRunResult`); section setting (`SSResultsMeta`, `SSDataPage`, `SSReporting`, …); rerun (`RerunContext`, `RerunRequest`, …); chat (`ChatRequest`, `ChatResponse`, `ChatRequestV2`, `ChatResponseV2`, `ChatConversationDetail`, `ChatContextSummary`, …); rule suggestion; categorization (`CategorizationRule`, `CategorizationExpression`, …); assistant (`Assistant*` family); evaluation (`EvaluationRow`, `EvaluationPage`, `EvaluationPatch`, `EvaluationImportPreview`, `EvaluationBulk*`, `CategorizationExportJob`, `CategorizationBulkJob`, …); workflow (`WorkflowState`, `WorkflowRow`, `AnalysisState`, `RevisionItem`); user profiles (`UserProfileKind`, `UserProfileRecord`). |
| `core/models/sources.model.ts` | `Workbook`, `Database`, `SqlResult`, `WorkbookSummary`, `UploadedWorkbook`, `DatabaseSummary`, `UploadedDatabase`, `UploadedQueryResult`, `DatasetDescriptor`, `DatasetDescriptorCreate`, `DatasetExtraction`, `BatchUpload`, `DatasetConsolidation`; front-only `CellRange`, `SourceKind`, `PendingDataset`, `Dataset`, `PALETTE` (5 range colors). |
| `controle-creation/models/controle.model.ts` | Wizard model: `ControlDefinition`, `StepNaming`, `SourceConfig`, `ControlRule`, `Condition`, `ConditionOp` (10 operators), `ControlAction`, `ActionType`, `SqlTransformation`, `PipelineTransformation`, … |
| `controle-creation/utils/control-serializer.ts` | `toControlJson(def)` produces the back-end JSON (`control_id`, `label`, `description`, `owner`, `created_at`, `data_ingestion.sources`, `data_transformation`, `process_control`, `action: { action: boolean }`). It drops `code`, `family`, `criticality`, `frequency`, `scheduling` and per-action config. `created_at` is generated on the client. |
| `features/categorization-ml/categorization-ml.model.ts` | `Ml*` types and parsers; constants `ML_MAX_BYTES` (16 MiB), `ML_FEATURES`. |
| `execution-audit/models/audit.model.ts` | `AuditSummary`, `CampaignSummary` and parts, `RuleActivity*`, `DataPreviewResponse`, `AuditStage` (`'raw'\|'transformed'\|'processed'`). |

`ControlRule` and `ControlDefinition` are defined twice with different shapes (`core/models.ts` and `controle-creation/models/controle.model.ts`).

### 6.7 Browser storage inventory

| Store | Key / name | Purpose | Source |
|---|---|---|---|
| `localStorage` | `hermes-lang` | UI language | `app.config.ts`, `shared/language-switcher.component.ts` |
| `localStorage` | `hermes_view_mode` | Controller/manager view | `services/view-mode.service.ts` |
| `localStorage` (via `LocalStorage`, key prefixed with `environment.secret + '-'`) | `sidebar-collapsed`, `userInfo`, `returnUrl` | Sidebar state, cached user, post-login target | `home.component.ts`, `authenticate.ts`, `auth-guard.ts`, `sso.ts`, `session-coordinator.ts` |
| `localStorage` (direct) | `hermes-session-leader`, `hermes-session-{activity\|lock\|refresh-request\|refreshed}` | Multi-tab leader election and cross-tab events | `services/session-coordinator.ts` |
| `sessionStorage` | `hermes-return-url` | Post-login redirect target | `services/navigation-url.ts`, `session-coordinator.ts` |
| `sessionStorage` | `hermes-assistant-turn:<conversationId>`, `hermes-assistant-confirm:<opId>:<revision>:<fingerprint>` | Active assistant turn id; idempotency key for confirmation | `shared/assistant-panel/assistant-panel.component.ts` |
| IndexedDB | DB `hermes-drafts` v2, store `envelopes` | Server-encrypted drafts | `services/encrypted-draft-store.ts` |
| `BroadcastChannel` | `hermes-session` | Cross-tab session messages | `services/session-coordinator.ts` |
| Cookies | `hermes_csrf` (read only) | CSRF double-submit token | `authenticate.ts`, `sso.ts`, `session-coordinator.ts`, `sources-api.service.ts`; `api.ts` reads a cookie named by the server |

---

## 7. Authentication and security

### 7.1 Login flow

```mermaid
sequenceDiagram
    participant U as User
    participant F as Front (Angular)
    participant B as Back (FastAPI /api)
    participant I as SSO / IdP
    U->>F: open /login, click Connect
    F->>B: browser navigates to {apiUrl}/login
    B->>I: redirect (OIDC authorization)
    I->>B: GET /api/openid?code=... (callback)
    B->>B: validate id_token, create opaque server session
    B-->>U: 302 {APP_ORIGINS}/sso + Set-Cookie hermes_session (HttpOnly) + hermes_csrf (readable)
    U->>F: /sso loads
    F->>B: GET /me (withCredentials)
    B-->>F: user + role + profiles + can_switch_view
    F->>B: GET /session/drafts
    alt drafts exist
        F-->>U: list Resume / Discard
    else none
        F-->>U: navigate to saved returnUrl or /
    end
```

Front-end specifics:

- `LoginComponent.onSso()` waits 200 ms and calls `Authenticate.login()` which sets `window.location.href = {apiUrl}/login`.
- The back end issues the cookies; the front never handles tokens. Cookie names come from back-end settings: `hermes_session` (session) and `hermes_csrf` (CSRF) (`hermes_back/app/config.py:42,47`).
- In `Sso.authenticateAndLoad()`, the user's roles are the `MyCompany-PrflFedrIden` claim plus the server-resolved `role`; the user is accepted only if one of `environment.USER`, `USER_MANAGER`, `ADMIN`, `controller`, `manager`, `admin` matches, else the app redirects to `/login?error=unauthorized`.
- After a lock and re-authentication, `SessionCoordinator.reconnect()` saves the current URL (`localStorage` `returnUrl` and `sessionStorage` `hermes-return-url`), sets state `reauthenticating`, and navigates to `{apiUrl}/login`. If the API origin differs from the page origin it also appends `?returnUrl=...`.

Back-end counterpart: `hermes_back/app/api/auth.py` (`/login`, `/openid`, `/me`, `/logout`). With `IS_DEV_MODE` the back end bypasses OAuth and creates a session for a fake `dev-user`; `get_current_user` also returns a fake admin in dev mode (`hermes_back/app/services/auth/security.py`).

### 7.2 Token storage, guards, roles

| Aspect | Behavior | Source |
|---|---|---|
| Token storage | The front stores **no token**. The session is an opaque server-side session referenced by an `HttpOnly` cookie. The OIDC token set stays server-side, encrypted. | `hermes_back/app/api/auth.py`, `services/auth/session_service.py` |
| Cookie attributes (back end) | `secure` and `samesite=none` with domain `.mycaas.intraMyCompany.fr` when not local; `samesite=lax` locally. Session cookie `max_age` = `session_absolute_timeout_seconds` (28,800 s). | `hermes_back/app/api/auth.py:32-38` |
| Session timeouts (back end defaults) | Idle 1,800 s, absolute 28,800 s, touch interval 30 s | `hermes_back/app/config.py:44-46` |
| `AuthGuard` | On every shell activation calls `Authenticate.me()`, stores user info, then checks `route.data.roles` with `hasRoles`. Missing role: navigates to `/forbidden` (no such route). Any error: clears user info, stores the target URL and navigates to `/login`. Logs several `console.log` lines (including the roles claim). | `services/auth-guard.ts` |
| `mlAdminGuard` | Calls `Authenticate.me()` on every entry; allows only `user.role === 'admin'`; others are redirected to `/`, errors to `/login`. Used for both `/admin/*` routes. | `features/categorization-ml/ml-admin.guard.ts` |
| `roleGuard(roles)` | Defined but unused | `services/role-guard.ts` |
| `[hasRole]` directive | Hides UI by role. Pure presentation; the server is the authority. | `shared/has-role.directive.ts` |
| Role resolution | Done server-side: `admin > manager > controller` from SSO groups through a role map and settings (`role_admin`, `role_user_manager`, `role_user`), then an admin e-mail allow-list `hermes_back/data/admins.json` can demote or promote to admin. The front reads `role` from `/me`. | `hermes_back/app/services/auth/security.py` |
| Business profiles | `profiles` (`ccc`, `datr`) from `/me`; front exposes `isCcc`/`isDatr`; grants managed by admins via `/api/admin/user-profiles` | `services/auth.service.ts`, `hermes_back/app/api/user_profiles.py` |
| Role-switch | Managers/admins can view the app as controller; `ViewModeService` blocks `manager` mode without `canSwitchView`. The `mlAdminGuard` explicitly checks the server session, not this simulated view. | `services/view-mode.service.ts` |

Admin-route mismatch to be aware of: the front guard `mlAdminGuard` accepts `role === 'admin'`. The back end for `/api/admin/user-profiles` requires **both** `role == admin` and presence in `data/admins.json` (`require_admin` + `admin` dependency in `hermes_back/app/api/user_profiles.py`). The ML back-end router only requires `role == admin` (`hermes_back/app/api/categorization_ml.py:13-15`).

### 7.3 Session lifecycle (`SessionCoordinator`)

| Constant | Value |
|---|---|
| Idle timeout (`IDLE_MS`) | 30 min |
| Warning lead (`WARNING_LEAD_MS`) | 2 min before lock |
| Activity throttle | 5 s |
| Leader heartbeat / timeout | 5 s / 15 s |
| Periodic draft save | every 60 s |

State machine (`SessionState`): `checking` to `authenticated` to `warning` to `locking` to `locked` to `reauthenticating`, or `anonymous`.

- Activity events: `pointerdown`, `keydown`, `touchstart`, `scroll` (only trusted events; ignored in `warning`, `locking` and `locked` so that only an explicit "stay connected" resets the countdown).
- `checkSession()` runs at start: `GET /me`, then `GET /session`; the remaining idle time returned by the server is used only when between 5 s and 30 min, otherwise the default is kept.
- `refresh()` (leader tab only): `POST /session/refresh` with `X-CSRF-Token`. On 401/403 it locks; on other failures it stays in `warning`. Follower tabs broadcast a `refresh-request` and optimistically update.
- `lock()`: state `locking`, stop periodic save, capture dirty drafts (each draft encrypted by `POST /session/drafts/encrypt` and stored in IndexedDB), clear in-memory drafts and user info, state `locked`, broadcast `lock`, and (leader only) `POST /session/lock`.
- `clearDraft(type)`: deletes matching IndexedDB entries and fires `DELETE /session/drafts/by-type/{type}`.
- Multi-tab: leader key `hermes-session-leader` in `localStorage`, `storage` events and a `BroadcastChannel('hermes-session')` carry `activity`, `lock`, `refresh-request`, `refreshed`.

Overlay: `SessionLockOverlayComponent` offers "stay connected" (`refresh()`) and "reconnect" (`reconnect()`) and warns if drafts could not be saved (`draftSaveFailed`).

### 7.4 HTTP interceptors

Registered in `app.config.ts`: `provideHttpClient(withFetch(), withInterceptors([credentialsInterceptor, sessionInterceptor]))`.

| Interceptor | File | Behavior |
|---|---|---|
| `credentialsInterceptor` | `core/credentials.interceptor.ts` | Clones every request with `withCredentials: true` so session cookies are sent. |
| `sessionInterceptor` | `core/session-interceptor.ts` | Skips these endpoints (path after removing `/api`): `/login`, `/openid`, `/logout`, `/session`, `/session/refresh`, `/session/lock`, `/session/drafts/encrypt`, `/session/drafts/decrypt`, `/me`. On a 401 for `GET`/`HEAD` without header `X-Hermes-Retry`: calls `SessionCoordinator.refresh$()` and, if successful, retries once with `X-Hermes-Retry: 1`; otherwise rethrows. On any other 401 (non-GET, or already retried): calls `SessionCoordinator.lock()` and rethrows. In dev mode it logs details with `console.error/log/warn`. |

There is **no global loading interceptor**, **no generic error-to-toast interceptor**, and **no retry for non-401 errors** (**Not found in the code**). Components handle errors locally (per-component `error`/`failed` signals).

### 7.5 CSRF

CSRF uses the double-submit pattern: the back end sets a non-HttpOnly cookie (`hermes_csrf`) and mutating endpoints compare the `X-CSRF-Token` header with it.

| Caller | Sends `X-CSRF-Token` |
|---|---|
| `Authenticate.logout()` | yes |
| `SessionCoordinator` (`/session/refresh`, `/session/lock`, `/session/drafts/encrypt`, `/session/drafts/by-type/...`) | yes |
| `Sso` (`/session/drafts/decrypt`, `DELETE /session/drafts/{id}`) | yes |
| `SourcesApiService` ML writes (`mlCsrf()`) | yes |
| `Api` assistant writes (`assistantWriteOptions()`) | yes (cookie name taken from `/ai/assistant/capabilities`) |
| All other `Api` writes (controls, executions, dispositions, inputs, evaluations, …) | **no** header added by the front |

The back-end routers for those other writes depend on `get_current_user` (session cookie) but, from the files read, do not add a CSRF dependency; the global `OriginValidationMiddleware` rejects a non-`GET`/`HEAD`/`OPTIONS` request whose `Origin` header is present and not in `settings.cors_origins` (`hermes_back/app/api/app.py`).

### 7.6 Other security-relevant behavior

| Topic | Finding |
|---|---|
| CORS | Configured in the back end: `CORSMiddleware` with `allow_origins = settings.cors_origins` (from `APP_ORIGINS`, default `http://localhost:4200`), `allow_credentials=True`, all methods and headers (`hermes_back/app/api/app.py`). |
| **XSS: `MarkdownPipe` (finding)** | `shared/markdown.pipe.ts` escapes HTML (`& < > "`) in every branch **except** paragraphs whose trimmed text starts with the literal `<pre>`: line 46 `if (block.startsWith('<pre>')) return block;` returns the raw block, and the result is marked trusted through `bypassSecurityTrustHtml`. This was reproduced by running the same logic in Node: input `<pre><img src=x onerror=alert(1)>` is output unescaped, whereas `<img src=x onerror=alert(1)>` is escaped. The pipe renders assistant and user chat messages (`shared/execution-chat/execution-chat.html:210,215`, `shared/rule-suggestion-chat/rule-suggestion-chat.html:67`). Its unit test does not cover this case. The doc comment in the file ("all text is escaped") is not accurate for this branch. |
| Other `[innerHTML]` | Only on translated strings: `loader-page.component.html:3,264` and `control-detail.html:1196,1200`. Angular's default sanitizer applies to these. |
| `bypassSecurityTrust*` | Only in `markdown.pipe.ts`. |
| `eval` / `new Function` | **Not found in the code.** |
| Open redirect | `isInternalUrl()` accepts only `/...` (no `//`, no `://`); used for `returnUrl` handling. `Sso.safeReturnUrl()` falls back to `/`. |
| Draft privacy | Drafts are encrypted by the back end (`/session/drafts/encrypt`) before being kept in IndexedDB; the in-memory registry is cleared on lock. |
| Secrets in the bundle | Whatever is placed in `window.env` (`secret`, `GPApiKey`, role names) is served to every browser as `/env.js`. `public/env.js` is git-ignored (`.gitignore:42`); the local copy contains the literal placeholders `${ENV_SECRET}` and `${NXIXB_GP_API_KEY}`. `secret` is used only as a prefix for `localStorage` keys (`services/local-storage.ts:12`). `GPApiKey` is declared and copied into `environment.ts` but **Not found** used anywhere else in `src/`. |
| Console logging | `AuthGuard` logs the URL and the roles claim; `SessionInterceptor` logs in dev mode only. |
| Content Security Policy / security headers | **Not found in the code** (`nginx.conf` sets none). |
| Cache | nginx adds `Cache-Control: public, max-age=1M` to every static response, including `env.js` (see section 13). |

---

## 8. Design system: colors, theme and styling

### 8.1 Styling approach

| Aspect | Finding | Source |
|---|---|---|
| Language | SCSS (`schematics: component: style: scss`; `inlineStyleLanguage: scss`) | `angular.json` |
| Global entry | `src/styles.scss` (1,016 lines) | `angular.json` `styles` |
| Design tokens | Two parallel sources: (1) SCSS variables in `src/styles/_charte.scss`, imported per component with `@use 'src/styles/charte' as c;` (header comment says so); (2) CSS custom properties on `:root` in `src/styles.scss` (lines 36-121) | `src/styles/_charte.scss`, `src/styles.scss` |
| MyCompany tokens | `@MyCompany/design-tokens/web/css/variables.css` and the icon font `symbols_89C3.css` are imported in `styles.scss` (lines 12-13) | `src/styles.scss` |
| Frameworks | **No** Tailwind, **no** Angular Material theme, **no** Bootstrap | `package.json` |
| Component styles | Per-component `.scss` via `styleUrl(s)`, some inline styles (e.g. `DashboardStatusPillComponent`, analytics charts) | component files |
| Theme file name | `_charte.scss`, "Charte graphique (inspiration MySecondCompany)" | `src/styles/_charte.scss:2` |
| Dark mode | **Not found in the code** (no `prefers-color-scheme`, no theme toggle) | grep of `src` |
| Material theme config | **Not applicable** (no Angular Material) | `package.json` |

Two token systems coexist and **do not agree on every value** (for example the muted text color: `$muted #8a7a9f` in SCSS vs `--muted #5b6b7b` in CSS variables; ink/text: `$ink #1a1326` vs `--text #1b2733`). Components use whichever system they import.

### 8.2 Color palette (SCSS tokens, `src/styles/_charte.scss`)

| Name | HEX / value | Usage (from the file's comments) |
|---|---|---|
| `$violet-900` | `#2b0f4d` | Deep aubergine |
| `$violet-800` | `#5b2188` | Institutional violet (buttons, accent titles) |
| `$violet-700` | `#7a35b0` | Primary violet (links, focus, accents) |
| `$violet-600` | `#8b46d6` | Brand violet (gradient end) |
| `$violet-500` | `#a864e8` | Brand violet |
| `$violet-400` | `#c061e8` | Brand violet |
| `$violet-300` | `#d6a8f2` | Light brand violet |
| `$ink` | `#1a1326` | Headings |
| `$body` | `#6b6478` | Body text |
| `$muted` | `#8a7a9f` | Secondary text / placeholders ("contrast WCAG AA+" per the file) |
| `$label` | `#463a57` | Form labels |
| `$bg-app` | `#f6f3fb` | Application (shell) background |
| `$bg-1` | `#f3eefb` | Mesh gradient, light |
| `$bg-2` | `#e7dbf6` | Mesh gradient, medium |
| `$bg-3` | `#dcccf1` | Mesh gradient, strong |
| `$surface` | `#ffffff` | Surfaces |
| `$glass` | `rgba(255,255,255,0.62)` | "Glass" card on light background |
| `$glass-brd` | `rgba(255,255,255,0.85)` | Glass card border |
| `$pill-active` | `#f1e9fa` | Active navigation pill highlight |
| `$border` | `#ece6f5` | Standard border |
| `$border-soft` | `rgba(91,33,136,0.18)` | Soft border |
| `$border-mid` | `rgba(91,33,136,0.22)` | Medium border |
| `$err-bg` | `#fcebee` | Error background |
| `$err-brd` | `#f3c0c9` | Error border |
| `$err-text` | `#9c1b34` | Error text |
| `$err-dot` | `#c0203f` | Error indicator |

### 8.3 CSS custom properties (`:root` in `src/styles.scss`)

| Variable | Value | Usage |
|---|---|---|
| `--primary` | `#5b2188` | Brand primary |
| `--primary-50` / `--primary-050` | `#f1e9fa` | Tinted backgrounds, focus ring |
| `--primary-100` | `#e7dbf6` | |
| `--primary-600` | `#7a35b0` | Hover/active, borders |
| `--primary-700` | `#4a1a6e` | |
| `--primary-900` | `#2b0f4d` | |
| `--primary-light` | `#d6a8f2` | |
| `--primary-mid` | `#8b46d6` | |
| `--accent` | `#7a35b0` | Accent |
| `--bg` | `#f4f6f9` | Neutral page background |
| `--bg-app` | `#f6f3fb` | App background |
| `--surface` | `#ffffff` | Cards |
| `--surface-alt` | `#f6f3fb` | Alternate surface |
| `--text` | `#1b2733` | Text |
| `--muted` | `#5b6b7b` | Secondary text |
| `--border` | `#ece6f5` | Borders |
| `--border-soft` | `rgba(91,33,136,0.18)` | Soft borders |
| `--ok` / `--success` | `#1a7f4b` | OK / success |
| `--success-bg` | `#e6f4ed` | Success background |
| `--ko` / `--error` | `#c0392b` | KO / error |
| `--error-bg` | `#fcebee` | Error background |
| `--error-brd` | `#f3c0c9` | Error border |
| `--warn` | `#8a6308` | Warning text |
| `--warning-bg` | `#fef9e7` | Warning background |
| `--grad-brand` | `linear-gradient(135deg, #5b2188, #8b46d6)` | Primary buttons |

Hard-coded colors that appear directly in `styles.scss` (not variables): badges `.badge-neutral` (`#f0f0f0` on `#555`) and `.badge-warning` (`#fef3c7` on `#92400e`); `.typ.excel` (`#e3f1e9` / `#1a7f4b`); `.typ.db` (`#f1e9fa` / `#5b2188`); sheet tabs `#eef2f6`, `#e4eaf0`, `#e2e8f0`; panels `#fbfcfd`; error panels `#fdf3f2` / `#f3c9c4`; warn panel `#fdf8ec` / `#ecd9a8`; `button.danger:hover` `#fbe6e3`; table-selection `#e7dbf6`; toast shadow `rgba(16,32,48,0.28)`; `.toast.ok::before` `#6ee7a8`.

Chart colors in the analytics components: comparison chart run A `#7a35b0`, run B `#3b82f6`; `AnalyticsKpiCard` default `#7a35b0` (`features/analytics/`). The OK/KO/Pending series colors are defined inside `analytics-chart.ts` (not itemised here).

Dashboard pill and segmented-bar colors: the "todo" segment is `#bdbdbd` (`features/dashboard/manager-overview/manager-overview.component.scss:121,145`). Other per-component palettes live in component `.scss` files and were not enumerated individually.

### 8.4 Typography

| Token | Value | Source |
|---|---|---|
| Display / brand font | `'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, sans-serif` (`$font-display`, `--font-brand`) | `_charte.scss`, `styles.scss` |
| Body font | `'Hanken Grotesk', -apple-system, BlinkMacSystemFont, sans-serif` (`$font-body`, `--font-body`; also set on `body`) | same |
| Mono font | `'IBM Plex Mono', ui-monospace, monospace` (`$font-mono`, `--font-mono`); `--mono` adds `"SF Mono", Menlo, Consolas` | same |
| Loading | Self-hosted woff2 (latin, latin-ext) for weights 400-800 / 400-700 / 400-600 | `src/styles/_fonts.scss` |

Scale (SCSS): `$t-h1 28px`, `$t-h2 24px`, `$t-title 22px`, `$t-lg 18px`, `$t-base 15px`, `$t-sm 13px`, `$t-xs 12px`, `$t-mono 11px`. CSS: `--text-xs 12px`, `--text-sm 13px`, `--text-base 15px`, `--text-lg 18px`, `--text-xl 22px`, `--text-2xl 28px`, `--text-3xl 32px`. Table headers use 12 px, weight 700, uppercase, letter-spacing `0.06em`. Global `h2` is 18 px; `h3` is 13 px uppercase with letter-spacing `0.4px`.

### 8.5 Spacing, radii, shadows, motion

| Category | Tokens |
|---|---|
| Spacing | SCSS `$s-1..$s-10` = 4, 8, 12, 16, 20, 24, 28, 32, 40 px (`$s-9` does not exist). CSS `--space-1..--space-10` plus `--space-12` (48 px). |
| Radii | SCSS `$r-sm 9px`, `$r-md 10px`, `$r-lg 12px`, `$r-xl 18px`, `$r-2xl 22px`, `$r-pill 50%`. CSS `--radius 10px`, `--radius-sm 6px`, `--radius-md 10px`, `--radius-lg 12px`, `--radius-xl 18px`, `--radius-full 9999px`. Note `--radius-sm` (6 px) differs from `$r-sm` (9 px). |
| Shadows | SCSS: `$sh-card 0 30px 80px rgba(70,30,120,.18)`, `$sh-soft 0 10px 30px rgba(70,30,120,.08)`, `$sh-btn 0 12px 30px rgba(123,53,176,.32)`, `$sh-btn-h 0 16px 38px rgba(123,53,176,.42)`, `$sh-logo 0 6px 18px rgba(123,53,176,.35)`. CSS: `--shadow`, `--shadow-sm`, `--shadow-md` (neutral blue-grey). |
| Motion | `$d-fast .18s`, `$d-base .25s`, mesh blobs `34s/42s/38s`, halo `16s`, spinner `.8s`, `$ease-out cubic-bezier(.2,.7,.2,1)`. Global keyframes `animate-fade-in-up` (0.35 s) and `animate-fade-in` (0.25 s) with utility classes `.animate-fade-in-up`, `.animate-fade-in`, `.animate-delay-1..5`. |
| Reduced motion | A global `@media (prefers-reduced-motion: reduce)` rule shortens all animations and transitions to 0.01 ms (`styles.scss:271-278`). |
| Gradients | `$grad-brand` (`#5b2188` to `#8b46d6`), `$grad-logo` (`#a864e8` to `#5b2188`), `$grad-mesh` (3-stop mesh). |

### 8.6 Reusable global styles (`src/styles.scss`)

| Class / selector | Purpose |
|---|---|
| `.badge`, `.badge-primary/-neutral/-warning/-success/-error` | Pill badges |
| `.btn`, `.btn-primary`, `.btn-secondary`, `.btn-sm` | Buttons (gradient primary; outlined secondary) |
| `.card-interactive` | Hover-lift card |
| `.mono`, `.muted`, `.row`, `.spacer`, `.visually-hidden`, `.sr-only` | Utilities |
| `.table` | Zebra table with sticky-style header, 12 px uppercase headers |
| `.field-error` | Inline error box |
| `.toast`, `.toast.visible`, `.toast.ok` | Toast host |
| `.page-head`, `main section`, `.vide-txt` | Page header and section card (note: `main section` styles **every** `<section>` inside `<main>` as a card) |
| Native element styling | `label`, `input/textarea/select`, `button` (primary-violet by default; `.fantome`, `.danger`, `.petit` variants) are styled globally |
| Loader styles | `.loader-grid`, `.source-switch`, `.source-tuile`, `table.excel`, `.schema-tree`, `.sql-editeur`, `.volet-config`, `table.donnees`, `.mapping-grille`, `.dataset-carte`, `.lot-*`, `.regle-*` (French class names, "ported from hermes-main") |
| `.app-header` rules | Legacy header styles retained although `app.component.spec.ts` asserts no `.app-header` is rendered |
| Focus | `:focus-visible { outline: 2px solid var(--primary-600); outline-offset: 2px }` |

### 8.7 Icons, images and assets

| Asset | Location | Use |
|---|---|---|
| Icon component | `NeoIconComponent` from `@MyCompany/neo-ng/icon` (17 files); icon font `symbols_89C3.css` from `@MyCompany/design-tokens` | Icons across list, detail, panels |
| Inline SVG | Navigation icons as `d` path strings in `HomeComponent`; flags in `language-switcher.component.html`; all charts | Sidebar, language switch, analytics |
| Logos | `public/logo_hermes.png`, `public/logo_hermes.svg`, `public/old_logo_hermes.png` | Login/SSO card, `app-hermes-mark`, favicon link (`index.html` uses `/logo_hermes.png`) |
| Favicon | `public/favicon.ico` | Present in `public/` (the `<link rel="icon">` in `index.html` points to the PNG logo, not the `.ico`) |
| i18n | `public/i18n/fr.json`, `public/i18n/en.json` | 2,465 leaf keys each, identical key sets (measured) |
| Repository images | `front_ava.png`, `front_hermes.png` at the root of `hermes_front/` | Not referenced by the application (screenshots) |

### 8.8 Responsiveness

Breakpoints found in `styles.scss`: `max-width: 1080px` (loader grid collapses to one column, rail becomes static, DB zone single column), `900px` (header gap and horizontal scrolling nav), `720px` (page padding, stacked controls), `480px` (compact mapping rows); `@media (pointer: coarse)` raises targets to `min-height: 44px` (inputs 40 px). Fluid sizing uses `clamp()` (e.g. main horizontal padding `clamp(24px, 1.667vw, 40px)`, loader rail width `clamp(340px, 25vw, 440px)`, excel preview height `clamp(320px, 50vh, 920px)`). Component stylesheets add their own media queries: 50 `@media` rules across 26 component `.scss` files (measured). Most frequent: `max-width: 600px` (7), `720px` (6), `480px` (5), `640px` (5), `768px` (3), `860px` (3); others 360, 540, 560, 700, 800, 900 px and one `min-width: 769px`. 8 rules honour `prefers-reduced-motion: reduce` and 4 use `no-preference`. The shell (`home.component.scss`) has two `max-width: 720px` rules: the topbar hides the breadcrumb, search and bell, and the sidebar shrinks to 72 px with labels hidden. There is no single shared breakpoint token; widths are repeated literally per file. Strategy: desktop-first (`max-width` queries), fluid `clamp()` sizing, CSS grid/flex with `minmax()`, plus touch-target enlargement.

### 8.9 Build budgets for styles

`angular.json` production budgets: `anyComponentStyle` warning 24 kB / error 40 kB; `initial` bundle warning 3 MB / error 5 MB. `styles.inlineCritical` is `false` and fonts are not inlined.

---

## 9. Front end <-> Back end integration

### 9.1 Communication model

| Aspect | Finding | Source |
|---|---|---|
| Client | Angular `HttpClient` with the Fetch backend (`withFetch()`) | `app.config.ts` |
| Base URL | `environment.apiUrl` (from `window.env.apiUrl`); `Api` additionally supports `window.HERMES_API_URL` and fallbacks (6.1). Local default in `public/env.js`: `http://localhost:8000/api`. | `core/api.ts:83-97`, `public/env.js` |
| Proxy | **Not found in the code**: no `proxy.conf.*` file and no `proxyConfig` in `angular.json`. In local development the front calls the back end directly at `http://localhost:8000/api` (CORS allows `http://localhost:4200` by default) | `angular.json`, `hermes_back/app/config.py:32` |
| Authentication | Session cookie (`withCredentials: true` on every request) + `X-CSRF-Token` on specific writes (7.5). No `Authorization` header. | interceptors |
| Formats | JSON for almost everything; `multipart/form-data` for uploads (`FormData`, no manual `Content-Type`); `responseType: 'blob'` for Excel/evidence/export downloads | `core/api.ts`, `sources-api.service.ts` |
| Error handling | `sessionInterceptor` handles 401 only. Everything else is handled per component (error signals / i18n keys such as `ASSISTANT`, `RERUN`, `ML` error maps). Typical mappings: 403/503 in the ML console block the UI; 409 in executions list shows a "running" message; evaluations map `detail.code` values. | interceptors, components |
| Retry | Only the 401-on-GET refresh-and-retry-once in `sessionInterceptor` (with header `X-Hermes-Retry`). Polling is `setTimeout`-based (executions 2 s, jobs 1-3 s). No generic retry/backoff. | `core/session-interceptor.ts` |
| Upload limits | Front chunk size 5 MiB (`uploadInputChunked`). Back end caps in `hermes_back/app/api/inputs.py:58-61,117-121`: `.xlsb` up to `MAX_UPLOAD_MB_XLSB = 100.0`; other Excel suffixes (`.xlsx`, `.xlsm`) up to `MAX_UPLOAD_MB_EXCEL = 3.0`; `.csv`/`.dset` up to `MAX_UPLOAD_MB_OTHER = 300`; single chunk max 6 MB (`MAX_CHUNK_BYTES`). Workbook uploads (`/workbooks`) use a separate limit `settings.upload_max_bytes` = 10,485,760 bytes (`hermes_back/app/config.py:150`). nginx `client_max_body_size 300M`. | back + `nginx.conf` |

### 9.2 Endpoint catalog

Legend: **Auth** = the router carries `Depends(get_current_user)` (session cookie required) unless stated. **CSRF** = the back end checks `X-CSRF-Token`. Front callers are `Api` = `src/app/core/api.ts`, `Src` = `src/app/core/api/sources-api.service.ts`, `Dash` = `src/app/core/api/dashboard-api.service.ts`, `Aud` = `src/app/execution-audit/services/audit-api.service.ts`. Back handlers are in `hermes_back/app/api/<file>`. All back-end URLs are prefixed `/api` in the table's first URL column (the front's `apiUrl` already includes `/api`). `{runId}` etc. are path parameters.

#### 9.2.1 Authentication and session

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/login` | `Authenticate.login()` (`services/authenticate.ts`), `SessionCoordinator.reconnect()` (browser navigation, not XHR) | `auth.py` `login` | public | none | 302 redirect | Start OIDC (dev mode: creates a dev session) |
| GET | `/api/openid` | none (IdP callback, browser) | `auth.py` `auth` | public | `code`, `state` | 302 to `{APP_ORIGINS}/sso` + cookies | OIDC callback, creates session |
| GET | `/api/me` | `Authenticate.me()` | `auth.py` `me` | cookie | none | user claims + `role`, `profiles`, `can_switch_view`, `MyCompany-PrflFedrIden` | Current user (`Cache-Control: no-store`) |
| POST | `/api/logout` | `Authenticate.logout()` | `auth.py` `logout` | cookie + CSRF | `{}` | 302 to `{APP_ORIGINS}/login`, cookies deleted | End session |
| GET | `/api/session` | `SessionCoordinator.checkSession()` | `session.py` `session_status` | cookie | none | `{status, user, idle_expires_at, absolute_expires_at}` or 401 `{status: absent\|locked\|revoked\|expired}` | Session state |
| POST | `/api/session/refresh` | `SessionCoordinator.refresh()` | `session.py` `refresh` | cookie + CSRF | `{}` | `{status:'active', user}` | Rotate refresh token, extend idle window |
| POST | `/api/session/lock` | `SessionCoordinator.lockAfterCapture()` | `session.py` `lock` | CSRF (no `get_current_user`) | `{}` | `{status:'locked'}` | Lock and drop cookie |
| POST | `/api/session/drafts/encrypt` | `SessionCoordinator` (capture/save) | `session.py` `encrypt_draft` | cookie + CSRF | `{draft_type, schema_version, label?, payload}` | envelope | Encrypt and store a draft |
| POST | `/api/session/drafts/decrypt` | `Sso.resumeDraft()` | `session.py` `decrypt_draft` | cookie + CSRF | `{envelope}` | `{payload}` | Decrypt draft |
| GET | `/api/session/drafts` | `Sso.loadDraftChoices()` | `session.py` `list_drafts` | cookie | none | `{drafts: [...]}` | List drafts |
| GET | `/api/session/drafts/{draftId}` | `Sso.resumeDraft()` | `session.py` `get_draft` | cookie | none | envelope | Fetch one draft |
| DELETE | `/api/session/drafts/by-type/{type}` | `SessionCoordinator.clearDraft()` | `session.py` `delete_draft_by_type` | cookie + CSRF | none | `{status:'deleted'}` | Delete drafts of a type |
| DELETE | `/api/session/drafts/{draftId}` | `Sso.discardDraft()/discardAll()` | `session.py` `delete_draft` | cookie + CSRF | none | `{status:'deleted'}` | Delete a draft |

#### 9.2.2 Dashboard and closing

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/dashboard/controller` | `Dash.getController` | `dashboard.py` `get_controller_dashboard` | `get_scope` (session) | `?period=YYYY-MM` | `ControllerDashboardResponse` | Controller board |
| GET | `/api/dashboard/manager` | `Dash.getManager`; also raw URL in `ManagerOverviewComponent.exportExcel()` | `dashboard.py` `get_manager_dashboard` | session | `?period` | `ManagerDashboardResponse` | Manager overview |
| GET | `/api/closing/milestones` | `Dash.getMilestones` (**no component calls it**) | `closing.py` `get_milestones` | `get_current_user` | `?period` | `MilestoneItem[]` | Closing milestones |
| PUT | `/api/closing/milestones/{id}` | `Dash.updateMilestone` (**no component calls it**) | `closing.py` `update_milestone` | session; manager/admin only | partial `MilestoneItem` | `MilestoneItem` | Edit milestone |

#### 9.2.3 Controls

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/controls` | `Api.listControls` | `controls.py` `list_controls` | session | none | `ControlSummary[]` | List controls |
| GET | `/api/controls/{id}` | `Api.getControl` | `get_control` | session | none | `ControlSummary` | Control summary |
| GET | `/api/controls/{id}/history` | `Api.getHistory` | `get_history` | session | `?cursor` | `HistoryResponse` | Audit journal |
| GET | `/api/controls/{id}/versions/{v}` | `Api.getVersion` | `get_version` | session | none | raw JSON | One version |
| **POST** | **`/api/controles`** | `Api.createControl` | **no matching route** | n/a | `ControlJson` | n/a | **MISMATCH, see 9.3** |
| POST | `/api/controls` | none | `create_control` | session | `{control_id, definition}` | `ControlVersionResponse` (201) | Create control (back-only) |
| POST | `/api/controls/{id}/versions` | `Api.createVersion` | `create_version` | session | `{definition, make_champion}` | `ControlVersionResponse` | New version |
| PUT | `/api/controls/{id}/champion` | `Api.setChampion` | `set_champion` | session | `{version}` | `ControlVersionResponse` | Promote champion |
| PUT | `/api/controls/{id}/planning` | `Api.updatePlanning` | `update_planning` | session | `{risk_level?, planning?, make_champion?}` | `ControlVersionResponse` | Save planning |
| DELETE | `/api/controls/{id}/versions/{v}` | `Api.deleteVersion` | `delete_version_endpoint` | session | none | 204 | Delete non-champion version |
| POST | `/api/controls/{id}/versions/{v}/toggle-rules` | `Api.toggleRules` | `toggle_rules` | session | `{enabled_rules, make_champion}` | `ControlVersionResponse` | Enable/disable rules |
| POST | `/api/controls/{id}/executions` | `Api.execute` | `start_execution` | session | `{sources, version?, control_date?, rules_source?}` | `ExecutionAccepted` (202) | Launch a run |
| POST | `/api/controls/{id}/validate-source` | `Api.validateSource` | `validate_source_route` | session | `{source_name, filename, version?}` | `ValidateSourceResult` | Check one file |
| POST | `/api/controls/{id}/dry-run` | `Api.dryRun` | `dry_run_route` | session | `{sources, version?, rules_source?}` | `DryRunResult` | Compatibility check |
| POST | `/api/controls/{id}/resolve` | none | `resolve_ranges` | session | n/a | `ResolveResponse` | Back-only |
| POST | `/api/controls/{id}/suggest-rules` | `Api.suggestRules` | `suggest_rules` | session | multipart `file`, `question`, `history`, `data_files` | `RuleSuggestionResponse` | AI rule suggestion |
| POST | `/api/controls/{id}/mapping-diagnostics` | `Api.mappingDiagnostics` | `mapping_assistance.py` `diagnostics` | session | `MappingContext` | diagnostics | Mapping diagnostics |
| POST | `/api/controls/{id}/mapping-assistance` | `Api.mappingAssistance` | `assistance` | session | context + `expected_sha256`, `diagnostic_ids` | explanations | AI mapping help |
| POST | `/api/controls/{id}/mapping-corrections` | `Api.correctMapping` | `corrections` | session | `MappingCorrectionsRequest` | `InputFile` (201) | Publish corrected mapping copy |
| GET | `/api/controls/{id}/categorization-rules` | `Api.getCategorizationRules` | `get_categorization_rules` | session | none | `dict[]` | List rules |
| POST | `/api/controls/{id}/categorization-rules/activity` | `Api.getCategorizationRuleActivity` | `get_categorization_rule_activity` | session | `{run_id?, rules?}` | `RuleActivityResponse` | Rule activity / draft preview |
| POST | `/api/controls/{id}/categorization-rules/save` | `RulesImportApi.saveRules` | `save_categorization_rules` | session | `{rules, base_version, make_champion}` | `ControlVersionResponse` | The draft of the rules page as one version (`core/rules-draft.ts` keeps the draft, also in `localStorage` under `hermes.rules-draft.<control>`). `make_champion` follows `ControlSummary.can_promote`; 409 (`detail.champion`) opens the "champion changed" question |
| PUT | `/api/admin/promotion-roles` | `AdminConsoleApi.setPromotionRoles` | `set_promotion_roles` | admin | `{roles}` | `PromotionRights` | Roles that may make a version the champion (administration console, card "Passage en champion"); read in `AdminOverview.promotion` |
| POST | `/api/controls/{id}/toggle-categorization-rules` | `Api.toggleCategorizationRules` | `toggle_categorization_rules` | session | `{enabled_rule_ids, make_champion}` | `ControlVersionResponse` | Toggle rules (no longer called by the rules page, which saves its draft) |
| POST | `/api/controls/{id}/upsert-categorization-rule` | `Api.upsertCategorizationRule` | `upsert_categorization_rule` | session | `{rule, make_champion}` | `ControlVersionResponse` | Add/update rule |
| DELETE | `/api/controls/{id}/categorization-rules/{ruleId}` | `Api.deleteCategorizationRule` | `delete_categorization_rule` | session | `?make_champion=true` | `ControlVersionResponse` | Delete rule |
| POST | `/api/controls/{id}/validate-categorization-rules` | `Api.validateCategorizationRules` | `validate_categorization_rules` | session | `{}` | `ColumnsValidationResult` | Check rule columns vs last OD file |
| GET | `/api/controls/{id}/occurrences` | `Api.listOccurrences` | `occurrences.py` `list_occurrences` | session + scope | `?limit` | `OccurrenceRead[]` | Occurrences |
| GET | `/api/controls/{id}/dispositions` | `Api.listDispositions` | `dispositions.py` `list_dispositions` | session | none | `DispositionResponse[]` | Judgements |
| GET | `/api/controls/{id}/evidence` | `Api.listEvidence` | `evidence.py` `list_evidence` | session | none | `EvidenceListResponse` | Attachments |
| POST | `/api/controls/{id}/evidence` | `Api.uploadEvidence` | `upload_evidence` | session | multipart `file` | `EvidenceFileRead` (201) | Upload attachment |
| GET | `/api/controls/{id}/evidence/{filename}` | `Api.downloadEvidence` | `download_evidence` | session | none | file | Download attachment |
| DELETE | `/api/controls/{id}/evidence/{filename}` | `Api.deleteEvidence` | `delete_evidence` | session | none | 204 | Delete attachment |

#### 9.2.4 Dispositions

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| POST | `/api/executions/{runId}/rows/{identityKey}/disposition` | `Api.judge` | `dispositions.py` `judge_row` | session | `{rule_name, judgment, reason, author}` | `Disposition` | Record a judgement |
| DELETE | `/api/dispositions/{id}` | `Api.revoke` | `revoke` | session | none | 204 | Revoke (dated, never deleted) |

#### 9.2.5 Inputs (uploads)

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/inputs` | `Api.listInputs` (**no component calls it**) | `inputs.py` `list_inputs` | session | none | `InputFileEntry[]` | List files |
| POST | `/api/inputs` | `Api.uploadInput` | `upload_input` | session | multipart `file`; `?sheet`, `?control_id` | `InputFileUploaded` (201) | Upload one file |
| POST | `/api/inputs/upload/init` | `Api.uploadInputChunked` | `chunked_init` | session | `{filename, total_size, sheet?, control_id?}` | `{upload_id, chunk_size}` | Start chunked upload |
| POST | `/api/inputs/upload/{id}/chunk` | `Api.uploadInputChunked` | `chunked_upload_chunk` | session | multipart `file`, `?index` | 200 | Send a chunk |
| POST | `/api/inputs/upload/{id}/complete` | `Api.uploadInputChunked` | `chunked_complete` | session | `{}` | `InputFileUploaded` (201) | Finish upload |

#### 9.2.6 Executions

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/executions` | `Api.listExecutions` | `executions.py` `list_executions` | session + scope | `control_id, status, since, until, limit<=200, offset` | `ExecutionSummary[]` | History |
| GET | `/api/executions/{runId}` | `Api.getExecution` | `get_execution` | session + scope | none | `ExecutionDetail` | One run |
| GET | `/api/executions/{runId}/steps` | none | `get_execution_steps` | session | n/a | n/a | Back-only |
| DELETE | `/api/executions/{runId}` | `Api.deleteExecution` | `delete_execution` | session | none | 204 | Delete terminal run |
| GET | `/api/executions/{runId}/rerun-context` | `Api.getRerunContext` | `rerun_context` | session + scope | none | `RerunContextResponse` | Rerun dialog data |
| POST | `/api/executions/{runId}/continue` | `FusedRunApi.continue` (`execution-detail/fused-run-api.ts`) | `continue_execution` | session + scope | `{steps: {rules_pass1, rules_pass2, q1, ml, ai, preexisting}}` or `{}` | `ExecutionAccepted` 202; a 409/422 `detail` string is shown as is | Resume a halted fused run with the chosen steps |
| POST | `/api/executions/{runId}/rerun` | `Api.rerunExecution` | `rerun_execution` | session + scope | `RerunRequest` | `ExecutionAccepted` (202) | Rerun |
| GET | `/api/executions/{runId}/artifacts` | `Api.listArtifacts` | `list_artifacts` | session | none | `ArtifactEntry[]` | Artifacts |
| GET | `/api/executions/{runId}/artifacts/{name}` | `Api.artifactUrl` (link) | `download_artifact` | session | none | file | Download artifact |
| GET | `/api/executions/{runId}/export-excel` | `Api.exportExcelUrl` (link) | `export_excel` | session | none | xlsx | Excel export |
| GET | `/api/executions/{runId}/rows` | `Api.listRows` | `list_rows` | session | `status, rule_name, limit, offset` | `RowsPageResponse` | Rows |
| GET | `/api/executions/{runId}/rows/{identityKey}/audit-detail` | `Api.getRowAuditDetail` | `row_audit_detail` | session | `rule_name, evaluations_offset, links_offset, limit` | `RowAuditDetail` | Dossier of an anomaly |
| GET | `/api/executions/{runId}/rules-summary` | `Api.getRulesSummary` | `rules_summary` | session | none | `RuleSummary[]` | Rule counts |
| GET | `/api/executions/{runId}/sections-summary` | `Api.getSectionsSummary` | `sections_summary` | session | none | `SectionSummary[]` | Section counts |
| GET | `/api/executions/{runId}/section-setting-results` | `Api.getSectionSettingMeta` | `section_setting_results_meta` | session | none | `SSResultsMeta` | SS metadata |
| GET | `/api/executions/{runId}/section-setting-results/{viewKey}` | `Api.getSectionSettingData` | `section_setting_results_data` | session | `limit, offset, search, sort, direction, filters (JSON)` | `SSDataPage` | SS data page |
| GET | `/api/executions/{runId}/section-setting-reporting` | `Api.getSectionSettingReporting` | `section_setting_reporting` | session | none | `SSReporting` | Chart data |
| GET | `/api/executions/{runId}/chat-context` | `Api.getChatContextSummary` | `get_chat_context` | session | none | `ChatContextSummary` | LLM context |
| GET | `/api/executions/{runId}/audit` | `Aud.getAuditSummary$` | `get_audit` | session | none | `ExecutionAudit` | Audit summary |
| GET | `/api/executions/{runId}/audit/data` | `Aud.getAuditData$` | `get_audit_data` | session | `stage, source?, limit?, offset?` | preview | Stage data preview |
| GET | `/api/executions/{runId}/audit/parcours-ligne/{rowUid}` | `Api.getRowAuditPath` (**no component calls it**) | `audit_parcours_ligne` | session | `limit, offset, links_offset` | path | Row path |
| GET | `/api/executions/{runId}/audit/bilan-execution` | none | `audit_bilan_execution` | session | n/a | n/a | Back-only |
| GET | `/api/executions/{runId}/audit/trouver-ligne` | none | `audit_trouver_ligne` | session | n/a | n/a | Back-only |
| GET | `/api/executions/{runId}/audit/lignes-par-regle/{regleId}` | none | `audit_lignes_par_regle` | session | n/a | n/a | Back-only |
| GET | `/api/executions/{runId}/audit/decisions-ia` | none | `audit_decisions_ia` | session | n/a | n/a | Back-only |
| GET | `/api/executions/{runId}/audit/comparer-executions/{otherRunId}` | none | `audit_comparer_executions` | session | n/a | n/a | Back-only |

#### 9.2.7 Categorization evaluations (nested under `/api/executions/{runId}/categorization-evaluations`)

The router is declared in `categorization_evaluations.py` with prefix `/{run_id}/categorization-evaluations` and included into the executions router (`executions.py:1804`), so it inherits `get_current_user`. Front base: `Api.evaluationsUrl(runId)`.

| Method | Sub-path | Front caller (`Api.`) | Back handler (`categorization_evaluations.py`) | Request | Response | Purpose |
|---|---|---|---|---|---|---|
| GET | `` | `listCategorizationEvaluations` | `list_evaluations` | `status, categories_modified, origins, operator_id, my_lines, limit, offset` | `EvaluationPage` | List |
| GET | `/summary` | `getCategorizationEvaluationSummary` | `summary` | none | `EvaluationSummary` | KPIs |
| GET | `/export` | `exportCategorizationEvaluations` (blob) | `export_evaluations` | same filters | xlsx | Excel export |
| POST | `/full-export` | `startCategorizationFullExport` (component currently hidden) | `start_full_export` | filters as query | `ExportJob` (202) | Start full export |
| GET | `/full-export/{jobId}` | `getCategorizationFullExport` | `get_full_export` | none | `ExportJob` | Job status |
| GET | `/full-export/{jobId}/file` | `downloadCategorizationFullExport` | `download_full_export` | none | file | Job file |
| POST | `/import/preview` | `previewCategorizationEvaluationImport` | `preview_evaluations` | multipart `file` | `EvaluationImportPreview` | Import preview |
| POST | `/import/{previewId}/commit` | `commitCategorizationEvaluationImport` | `commit_evaluations` | none | `EvaluationImportCommit` | Commit import |
| GET | `/operators` | `getCategorizationEvaluationOperators` | `operator_options` | none | `EvaluationOperators` | Operators |
| POST | `/bulk` | `bulkCategorizationEvaluations` | `bulk_evaluations` | `EvaluationBulkRequest` | `EvaluationBulkResponse` | Bulk edit |
| GET | `/processed-rows` | `listCategorizationProcessedRows` | `list_processed_rows` | filters + `column_filters` (JSON) | `ProcessedRowsPage` | Grid rows |
| GET | `/comments` | `getCategorizationEvaluationComments` | `comments` | none | `CommentOption[]` | Comment codes |
| GET | `/taxonomy` | `getCategorizationTaxonomy` | `get_taxonomy` | none | `TaxonomyMacro[]` | Taxonomy |
| GET | `/analysis` | `getCategorizationAnalysis` | `get_analysis` | none | `AnalysisState` | Analysis state |
| POST | `/close` | `closeCategorizationAnalysis` | `close_analysis` | `{}` | `AnalysisState` | Close |
| POST | `/reopen` | `reopenCategorizationAnalysis` | `reopen_analysis` | `{reason}` | `AnalysisState` | Reopen |
| POST | `/decisions/bulk` | `decideCategorizationRows` | `decide_bulk` | `WorkflowBulkDecisionRequest` | `WorkflowDecisionResult` | Bulk decision |
| POST | `/bulk-by-filter` | `startCategorizationBulkByFilter` | `bulk_by_filter_evaluations` | `EvaluationBulkByFilterRequest` | `BulkJob` (202) | Bulk by filter |
| POST | `/decisions/bulk-by-filter` | `startCategorizationDecisionByFilter` | `decide_by_filter` | `WorkflowDecisionByFilterRequest` | `BulkJob` (202) | Decision by filter |
| GET | `/bulk-jobs/{jobId}` | `getCategorizationBulkJob` | `get_bulk_job` | none | `BulkJob` | Job status |
| GET | `/{rowUid}` | `getCategorizationEvaluation` | `get_evaluation` | none | `EvaluationRow` | One evaluation |
| PATCH | `/{rowUid}` | `patchCategorizationEvaluation` | `patch_evaluation` | `EvaluationPatch` | `EvaluationRow` | Update |
| GET | `/{rowUid}/workflow` | `getCategorizationWorkflow` (**no component calls it**) | `get_workflow` | none | `WorkflowRow` | Workflow state |
| GET | `/{rowUid}/revisions` | `getCategorizationRevisions` (**no component calls it**) | `get_revisions` | none | `RevisionItem[]` | Revisions |
| POST | `/{rowUid}/decision` | `decideCategorizationRow` (**no component calls it**) | `decide_row` | `WorkflowDecisionRequest` | `WorkflowDecisionResult` | Single decision |
| GET | `/{rowUid}/application-proposal` | `getCategorizationApplicationProposal` | `get_application_proposal` | none | `ApplicationProposal` | Proposal |
| GET | `/{rowUid}/rationale` | `getCategorizationEvaluationRationale` (**no component calls it**) | `get_rationale` | none | `EvaluationRationale` | Rationale |

#### 9.2.8 AI chat (legacy `/api/ai/chat*`)

All handlers in `hermes_back/app/api/ai_sql.py` (router prefix `/ai`, mounted with prefix `/api`). The router declaration has no dependencies, but every handler takes `current_user: dict = Depends(get_current_user)` (module docstring line 14: "get_current_user sur tous les endpoints"), so all require the session cookie. Chat endpoints do not check CSRF.

| Method | URL | Front caller (`Api.`) | Back handler | Request | Response | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/ai/chat/models` | `getChatModels` | `list_chat_models` | none | `ChatModelsResponse` | Allowed models |
| POST | `/api/ai/chat` | `chatWithContext` (**no component calls it**) | `chat_with_context` (registered by `add_api_route`) | `ChatRequest` | `ChatResponse` | Stateless chat |
| POST | `/api/ai/chat/v2` | `chatWithPersistence` | `chat_with_persistence` (`add_api_route`) | `ChatRequestV2` | `ChatResponseV2` | Persisted chat |
| POST | `/api/ai/chat/conversations` | `createConversation` | `create_conversation` | `ChatConversationCreate` | `ChatConversationDetail` | New conversation |
| GET | `/api/ai/chat/conversations` | `listConversations` | `list_conversations` | `run_id, limit, offset` | `ChatConversationList` | List |
| GET | `/api/ai/chat/conversations/{id}` | `getConversation` | `get_conversation` | none | `ChatConversationDetail` | Detail |
| DELETE | `/api/ai/chat/conversations/{id}` | `deleteConversation` | `delete_conversation` | none | 204 | Delete one |
| DELETE | `/api/ai/chat/conversations` | `deleteAllConversations` | `delete_all_conversations` | none | 204 | Delete all |
| GET | `/api/ai/chat/conversations/{id}/artifacts` | `getConversationArtifacts` (**no component calls it**) | `list_conversation_artifacts` | none | `ChatArtifact[]` | Office artifacts |
| GET | `/api/ai/chat/conversations/{id}/messages/{messageId}/audit-evidence` | `getChatAuditEvidence` | `get_chat_audit_evidence` | `proof_index, offset, links_offset` | `ChatAuditEvidence` | Evidence for a message |
| POST | `/api/ai/sql-gen` | direct `HttpClient` in `StepLogicComponent.generateSql` | `generate_sql` (`add_api_route`) | `{business_spec, sources, identity_columns, control_id}` | `{sql_query, sql_ref, generated_at}` (201) | Generate SQL |
| GET | `/api/ai/sql-gen`, `/api/ai/sql-gen/{id}` | none | `list_generated_sql`, `get_generated_sql` | n/a | n/a | Back-only |
| DELETE | `/api/ai/sql-gen/{id}` | none | `delete_generated_sql` | n/a | n/a | Back-only |

#### 9.2.9 Global assistant (`/api/ai/assistant/*`)

Router in `assistant.py`: prefix `/api/ai/assistant`, router-level `get_current_user` and `Cache-Control: no-store`. Write endpoints use `mutation` (origin check, CSRF, assistant enabled) except `messages` which uses `csrf_write`.

| Method | Sub-path | Front caller (`Api.`) | Back handler | Request | Response |
|---|---|---|---|---|---|
| GET | `/capabilities` | `getAssistantCapabilities` | `capabilities` | none | flags, models, limits, `csrf_cookie_name` |
| GET | `/controls` | `searchAssistantControls` | `search_controls` | `query, limit` | `ControlSummary[]` |
| GET | `/controls/{id}/versions/{v}` | `getAssistantControl` | `get_control` | none | `ControlDetail` |
| GET | `/inputs` | `listAssistantInputs` | `list_inputs` | `limit, offset` | `InputEntry[]` |
| POST | `/conversations` | `createAssistantConversation` | `create_conversation` | `{}` | `ConversationRead` (201) |
| GET | `/conversations` | `listAssistantConversations` | `list_conversations` | `limit, offset` | `ConversationList` |
| GET | `/conversations/{id}` | `getAssistantConversation` | `get_conversation` | none | `ConversationRead` |
| DELETE | `/conversations/{id}`, `/conversations` | none | `delete_conversation`, `delete_all_conversations` | n/a | 204 (back-only) |
| POST | `/conversations/{id}/acknowledgement` | `acknowledgeAssistantChat` | `acknowledge_chat` | `{notice_version:'chat-paid-v1', acknowledged:true}` | `ConversationRead` |
| POST | `/conversations/{id}/messages` | `sendAssistantMessage` | `send_message` | `AssistantMessageCreate` | `TurnRead` |
| GET | `/conversations/{id}/turns/{requestId}` | `getAssistantTurn` | `get_turn` | none | `TurnRead` |
| GET | `/conversations/{id}/artifacts` | `listAssistantArtifacts` (**no component calls it**) | `list_private_artifacts` | none | `ArtifactRead[]` |
| GET | `/conversations/{id}/artifacts/{artifactId}/download` | none | `download_private_artifact` | n/a | back-only |
| POST | `/operations` | `createAssistantOperation` | `create_operation` | `AssistantOperationCreate` | `OperationRead` (201) |
| GET | `/operations` | `listAssistantOperations` | `list_operations` | `conversation_id, limit, offset` | `OperationRead[]` |
| GET | `/operations/{id}` | `getAssistantOperation` | `get_operation` | none | `OperationRead` |
| PUT | `/operations/{id}/sources` | `selectAssistantSources` | `select_sources` | `AssistantSourceSelection` | `OperationRead` |
| POST | `/operations/{id}/prepare` | `prepareAssistantOperation` | `prepare` | `{revision}` | `PreparationResult` |
| POST | `/operations/{id}/confirm` | `confirmAssistantOperation` | `confirm` | `AssistantConfirmationRequest` | `ConfirmationRead` (202) |
| GET | `/operations/{id}/status` | `getAssistantOperationStatus` | `operation_status` | none | `OperationStatus` |
| GET | `/operations/{id}/summary` | `getAssistantExecutionSummary` | `execution_summary` | none | `ExecutionSummary` |

#### 9.2.10 Data sources and datasets

| Method | URL | Front caller (`Src.`) | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/workbook` | `workbook$` | `sources.py` `get_workbook` | session | none | `WorkbookRead` | Demo workbook (mock data) |
| GET | `/api/detection` | `detection$` | `get_detection` | session | none | `dict` | Demo detection |
| GET | `/api/database` | `database$` | `get_database` | session | none | `DatabaseRead` | Demo database |
| GET | `/api/sql/default` | `defaultSql$` | `get_default_sql` | session | none | `{sql}` | Demo SQL |
| POST | `/api/sql/execute` | `executeSql$` | `execute_sql` | session | `{sql}` | `SqlResultRead` | Returns simulated data; the SQL is **not executed** (documented in the handler) |
| POST | `/api/workbooks` | `uploadWorkbook$` (**unused**) | `workbooks.py` `upload_workbook` | session | multipart | `WorkbookSummaryRead` (201) | Upload one workbook |
| POST | `/api/workbooks/batch` | `uploadWorkbooks$` | `upload_workbooks` | session | multipart `files` | `BatchUploadRead` (207) | Upload several |
| GET | `/api/workbooks` | `uploadedWorkbooks$` (**unused**) | `list_workbooks` | session | none | `WorkbookSummaryRead[]` | List |
| GET | `/api/workbooks/{id}` | `uploadedWorkbook$` | `get_workbook` | session | none | `UploadedWorkbookRead` | Detail |
| GET | `/api/workbooks/{id}/detection` | `uploadedDetection$` | `get_detection` | session | none | `dict[str,str]` | Detected ranges |
| DELETE | `/api/workbooks/{id}` | `deleteWorkbook$` (**unused**) | `delete_workbook` | session | none | 204 | Delete |
| POST | `/api/databases` | `uploadDatabase$` | `databases.py` `upload_database` | session | multipart | `DatabaseSummaryRead` (201) | Upload SQLite |
| GET | `/api/databases` | `uploadedDatabases$` (**unused**) | `list_databases` | session | none | list | List |
| GET | `/api/databases/{id}` | `uploadedDatabase$` | `get_database` | session | none | `UploadedDatabaseRead` | Detail |
| POST | `/api/databases/{id}/query` | `runQuery$` | `run_query` | session | `{sql}` | `UploadedQueryResultRead` | Read-only query (422 with reason on refusal) |
| DELETE | `/api/databases/{id}` | `deleteDatabase$` (**unused**) | `delete_database` | session | none | 204 | Delete |
| POST | `/api/datasets` | `createDescriptor$` | `datasets.py` `create_descriptor` | session | `DatasetDescriptorCreate` | `DatasetDescriptorRead` (201) | Create descriptor |
| GET | `/api/datasets` | `descriptors$` | `list_descriptors` | session | `?filename` | list | List descriptors |
| GET | `/api/datasets/{id}` | none | `get_descriptor` | session | n/a | n/a | Back-only |
| PATCH | `/api/datasets/{id}` | `updateDescriptor$` (**unused**) | `update_descriptor` | session | partial | `DatasetDescriptorRead` | Update |
| DELETE | `/api/datasets/{id}` | `deleteDescriptor$` (**unused**) | `delete_descriptor` | session | none | 204 | Delete |
| POST | `/api/datasets/{id}/apply` | `applyDescriptor$` (**unused**) | `apply_descriptor` | session | `{workbook_id}` | `DatasetExtractionRead` | Apply to one workbook |
| POST | `/api/datasets/{id}/apply-all` | `applyDescriptorToAll$` | `apply_descriptor_to_all` | session | `{}` | `DatasetConsolidationRead` | Apply to all matching |

Router mounts: workbooks/databases/datasets/sources are included with prefix `/api` (`app.py:285-290`) and each carries `Depends(get_current_user)`.

#### 9.2.11 User profiles and ML administration

| Method | URL | Front caller | Back handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|---|
| GET | `/api/admin/user-profiles` | `Api.listUserProfiles` | `user_profiles.py` `list_profiles` | `require_admin` (admins.json) + admin role | none | `UserProfile[]` | List |
| PUT | `/api/admin/user-profiles` | `Api.grantUserProfile` | `grant_profile` | same | `{email, profile}` | `UserProfile` (201) | Grant |
| DELETE | `/api/admin/user-profiles/{id}` | `Api.revokeUserProfile` | `revoke_profile` | same | none | 204 | Revoke |
| GET | `/api/admin/categorization-ml/datasets` | `Src.mlDatasets$` | `categorization_ml.py` `list_entries` (`/{kind}`) | admin role (+ CSRF on writes) | `limit, offset` | list | Datasets |
| GET | `/api/admin/categorization-ml/campaigns` | `Src.mlCampaigns$` | `categorization_ml_data.py` `campaigns` | admin | `limit, offset` | list | Campaigns |
| POST | `/api/admin/categorization-ml/datasets/preview` | `Src.mlPreview$` | `preview_dataset` | admin + CSRF | JSON | preview | Preview import |
| POST | `/api/admin/categorization-ml/datasets/import` | `Src.mlImport$` | `categorization_ml.py` `import_dataset` | admin + CSRF | JSON | dataset (201) | Import |
| POST | `/api/admin/categorization-ml/datasets/campaigns` | `Src.mlCampaignImport$` | `campaign_dataset` | admin + CSRF | JSON | prepared (201) | Import campaign |
| POST | `/api/admin/categorization-ml/datasets/labels` | `Src.mlLabelsImport$` | `label_dataset` | admin + CSRF | JSON | prepared (201) | Import labels |
| GET | `/api/admin/categorization-ml/jobs` | `Src.mlJobs$` | `list_entries` | admin | `limit, offset` | list | Jobs |
| GET | `/api/admin/categorization-ml/jobs/{id}` | `Src.mlJob$` | `detail` (`/{kind}/{identifier}`) | admin | none | job | Job detail |
| POST | `/api/admin/categorization-ml/jobs` | `Src.mlLaunch$` | `create_job` | admin + CSRF | `{dataset_id, seed}` | job (202) | Launch training |
| GET | `/api/admin/categorization-ml/models` | `Src.mlModels$` | `list_entries` | admin | `limit, offset` | list | Models |
| GET | `/api/admin/categorization-ml/models/{id}` | `Src.mlModel$` | `detail` | admin | none | model | Model |
| POST | `/api/admin/categorization-ml/comparisons` | `Src.mlComparison$` | `comparison` | admin + CSRF | JSON | report | Compare |
| GET | `/api/admin/categorization-ml/deployment` | `Src.mlDeployment$` | `deployment` | admin | none | deployment | Current deployment |
| GET | `/api/admin/categorization-ml/deployment/history` | `Src.mlHistory$` | `deployment_history` | admin | `limit` | list | History |
| POST | `/api/admin/categorization-ml/deployment/promote` | `Src.mlPromote$` | `deploy` (`/deployment/{action}`) | admin + CSRF | `MlPromote` | deployment | Promote |
| POST | `/api/admin/categorization-ml/deployment/rollback` | `Src.mlRollback$` | `deploy` | admin + CSRF | `MlRollback` | deployment | Rollback |
| GET | `/api/admin/categorization-ml/taxonomy/{version}` | `Src.mlTaxonomy$` | `categorization_ml_data.py` `taxonomy` | admin | none | taxonomy | Taxonomy |
| GET | `/api/admin/categorization-ml/metrics/drift` | `Src.mlDrift$` | `drift` | admin | `campaign_id, baseline_campaign_id?, min_support` | drift | Drift |
| POST / GET | `/api/admin/categorization-ml/observations` | none | `observation`, `observations` | admin | n/a | n/a | Back-only |

(The `/{kind}` list route is matched by `datasets`, `jobs`, `models`; the `campaigns` route is declared in a different router module.)

#### 9.2.12 Back-end-only routers (no front-end caller found)

| Router | File and auth | Routes (handler) |
|---|---|---|
| Logs | `logs.py`, prefix `/api/logs`. Not session-based: each handler depends on `_require_api_key` (`X-API-Key`), which is **skipped when `NXIXB_GP_API_KEY` is empty** | `GET /api/logs` (`get_logs`), `GET /api/logs/stats` (`get_logs_stats`), `GET /api/logs/export` (`export_logs`), `DELETE /api/logs` (`delete_logs`), `DELETE /api/logs/purge` (`purge_old_logs`) |
| Templates | `templates.py`, `get_current_user` | `GET /api/templates` (`list_templates`), `POST /api/templates` (`upload_template`, multipart `template_id` + `file`) |
| Schedules | `schedules.py`, `get_current_user` | `GET /api/schedules` (`list_schedules`), `GET /api/schedules/{control_id}` (`get_schedule`), `PUT /api/schedules/{control_id}` (`update_schedule`) |
| Occurrence actions | `occurrences.py`, `get_current_user` | `GET /api/occurrences/{id}` (`get_occurrence`), `POST /api/occurrences/{id}/close` (`close_occurrence`), `POST /api/occurrences/{id}/validate` (`validate_occurrence`), `POST /api/occurrences/{id}/waive` (`waive_occurrence`, body `WaiveRequest`) |
| Health | `app.py` | `GET /api/health` (`health`, public, `HealthResponse`) |

### 9.3 Mismatches and observations

| # | Finding | Evidence |
|---|---|---|
| 1 | **Front calls a route the back end does not expose.** `Api.createControl()` posts to `/api/controles` (`core/api.ts:234`). The back end exposes `POST /api/controls` (`controls.py:229`) whose body is `{control_id, definition}` (`ControlCreateRequest`), not the flat `ControlJson` the wizard sends. No `controles` string exists anywhere in `hermes_back/app`. The wizard's final "Create" action therefore cannot succeed against this back end as written. The doc comment in `controls-list.ts:19` also mentions `GET /api/controles` (stale). | `core/api.ts:234`, `controle-creation.component.ts`, `hermes_back/app/api/controls.py:228-236`, `schemas.py` `ControlCreateRequest` |
| 2 | **Response type mismatch on create.** Front types the response as `ControlDefinition`; back returns `ControlVersionResponse`. | same |
| 3 | **Front methods with no caller** (dead code in the facade): `Api.chatWithContext`, `decideCategorizationRow`, `getCategorizationEvaluationRationale`, `getCategorizationRevisions`, `getCategorizationWorkflow`, `getConversationArtifacts`, `getRowAuditPath`, `listAssistantArtifacts`, `listInputs`; `Src.uploadWorkbook$`, `uploadedWorkbooks$`, `deleteWorkbook$`, `uploadedDatabases$`, `deleteDatabase$`, `updateDescriptor$`, `deleteDescriptor$`, `applyDescriptor$`; `Dash.getMilestones`, `updateMilestone`. (Measured by searching non-spec `.ts`/`.html`; `getRowAuditPath` and `setAssistantCsrfCookieName` are referenced only by specs.) | grep results |
| 4 | **Back-end routes with no front caller**: everything in 9.2.12, plus `POST /api/controls`, `POST /api/controls/{id}/resolve`, `GET /api/executions/{id}/steps`, five `/audit/*` French-named routes (`bilan-execution`, `trouver-ligne`, `lignes-par-regle`, `decisions-ia`, `comparer-executions`), `GET/DELETE /api/ai/sql-gen*`, `GET /api/datasets/{id}`, assistant `DELETE /conversations*` and artifact download, ML `observations`. | route tables above |
| 5 | **Demo endpoints in use.** The loader's demo source calls `/api/workbook`, `/api/detection`, `/api/database`, `/api/sql/default`, `/api/sql/execute`, which return mock data (`services/legacy/mock_sources.py`); `/sql/execute` ignores the submitted SQL by design. | `sources.py` |
| 6 | **Manager Excel export is not an Excel export.** `ManagerOverviewComponent.exportExcel()` opens `/api/dashboard/manager?period=...` (JSON) with a relative URL (not `environment.apiUrl`). | `manager-overview.component.ts` |
| 7 | **CSRF coverage differs between front and back.** The front omits `X-CSRF-Token` on most `Api` writes; from the back-end files read, CSRF dependencies exist on `auth.py` (`/logout`), `session.py`, the ML router, and the assistant router only. | 7.5 |
| 8 | **Admin check differs between the two admin screens.** See 7.2. | `ml-admin.guard.ts` vs `user_profiles.py` |
| 9 | **Legacy chat router auth is per handler, not per router.** `ai_sql.py:133` declares `APIRouter(prefix="/ai")` with no dependencies; each handler adds `Depends(get_current_user)` itself (verified by grep). A new route added without that parameter would be public. | `ai_sql.py` |
| 10 | **`getApiUrl()` (module function in `core/api.ts:83`) vs `environment.apiUrl`** are two resolution paths for the base URL. `Api` may fall back to `/api` or a host derived by stripping `-front`; other services use `environment.apiUrl` only. | `core/api.ts:83-97` |
| 11 | **Cross-origin cookie domain.** The back end sets cookie domain `.mycaas.intraMyCompany.fr` outside local mode; this is a deployment assumption not visible in the front. | `hermes_back/app/api/auth.py:33` |

---

## 10. Configuration and environments

### 10.1 Runtime environment (`window.env`)

`src/app/environments/environment.ts` declares `interface Env` and exports `environment` with the following fields, each read from `window.env?.<name>` (`undefined` if `env.js` is absent):

| Field | `public/env.js` (local copy) | `public/env.template.js` placeholder | Used by |
|---|---|---|---|
| `isProd` | `'false'` | `${ENV_IS_PROD}` | **Not found** used elsewhere in `src/` |
| `apiUrl` | `http://localhost:8000/api` | `${ENV_API_URL}` | All HTTP services, `Authenticate`, `SessionCoordinator` |
| `sharepointUrl` | `SHAREPINT_URL/IAForESG-RAG/Documents%20partages/` | `${ENV_SHAREPOINT_URL}` | **Not found** used elsewhere in `src/` |
| `GPApiKey` | `${NXIXB_GP_API_KEY}` | `${NXIXB_GP_API_KEY}` | **Not found** used elsewhere in `src/` |
| `secret` | `${ENV_SECRET}` | `${ENV_SECRET}` | Prefix for `LocalStorage` keys |
| `ADMIN` | `NXIH1-ASHTAG_FINSAIGHT_HERMES_ADMIN` | `${ROLE_ADMIN}` | Route data, `Sso` role check |
| `USER` | `NXIH1-ASHTAG_FINSAIGHT_HERMES_USER` | `${ROLE_USER}` | same |
| `USER_MANAGER` | `NXIH1-ASHTAG_FINSAIGHT_HERMES_USER_MANAGER` | `${ROLE_USER_MANAGER}` | same |

How the placeholders are replaced in a deployment is **Not found in the code**: the `Dockerfile` has no `envsubst` and no `CMD`/`ENTRYPOINT`, and nothing else in `hermes_front` performs the substitution. `GEMINI.md` and `AGENTS.md` assert that `env.template.js` is processed by `envsubst` at container start; that claim cannot be confirmed from the repository. `public/env.js` is git-ignored (`.gitignore:42`) yet is copied by the `angular.json` assets glob (`public/**/*`), so the file on disk at build time is shipped. (nginx also serves it with a long cache lifetime, see section 13.)

There are **no** `environment.development.ts` / `environment.prod.ts` build-time file replacements (`angular.json` has no `fileReplacements`). Dev, staging and prod differ only by the content of `env.js`. A "staging" configuration: **Not found in the code**.

### 10.2 Build configurations (`angular.json`)

| Setting | Value |
|---|---|
| Project name | `hermes_front` (`projectType: application`, `prefix: app`, `sourceRoot: src`) |
| Builder | `@angular/build:application` |
| Entry | `browser: src/main.ts`, `index: src/index.html`, `tsConfig: tsconfig.app.json` |
| Assets | `{ glob: '**/*', input: 'public', output: '.' }` |
| Styles | `src/styles.scss`, `inlineStyleLanguage: scss` |
| `production` (default) | `optimization: { scripts: true, styles: { minify: true, inlineCritical: false }, fonts: { inline: false } }`, `outputHashing: all`, budgets: initial 3 MB warn / 5 MB error; `anyComponentStyle` 24 kB warn / 40 kB error |
| `development` | `optimization: false`, `extractLicenses: false`, `sourceMap: true` |
| `dev-sync` | `optimization: false`, `extractLicenses: false`, `sourceMap: true`, `outputHashing: none`. **Not referenced by `serve` or any `package.json` script.** |
| `serve` | `@angular/build:dev-server`; `development` (default) and `production` configurations. **No `proxyConfig`.** Default port (4200 is the value assumed by `playwright.config.ts` and `README.md`). |
| `test` | `@angular/build:unit-test` (no options; Vitest) |
| `lint` | `@angular-eslint/builder:lint`, files `src/**/*.ts` and `src/**/*.html` |
| `extract-i18n` | `@angular/build:extract-i18n` (unused; i18n is ngx-translate, not Angular i18n) |
| CLI | `packageManager: npm`, `analytics: false` |

TypeScript projects: `tsconfig.json` (strict options, `strictTemplates`, `strictInjectionParameters`, `strictInputAccessModifiers`; `files: []` with references), `tsconfig.app.json` (`src/**/*.ts` excluding specs, `types: []`), `tsconfig.spec.json` (`src/**/*.d.ts`, `src/**/*.spec.ts`, `types: ['vitest/globals']`).

### 10.3 Other configuration files

| File | Purpose |
|---|---|
| `.editorconfig` | UTF-8, spaces (2), LF final newline, single quotes for `.ts` |
| `eslint.config.js` | Flat config; Angular selector rules; "ratchet" rules (`prefer-on-push-component-change-detection`, `prefer-standalone`, bans on `BehaviorSubject`/`ReplaySubject`, direct `HttpClient`, `NgModule`) |
| `eslint-suppressions.json` | Baseline of existing violations (must not be edited by hand/agents per `AGENTS.md`) |
| `kilo.jsonc`, `.kilo/` | AI-agent tooling config (permissions, commands, guardian agent) |
| `scripts/protected-files.json` | List of files that need human validation (routes, app config, API services, models, `authenticate.ts`, `package.json`, `angular.json`, `env.template.js`) |
| `hermes_front.code-workspace`, `.vscode/*` | Editor config (tasks `start`/`test`, launch) |
| `playwright.config.ts` | `testDir ./e2e`, base URL `HERMES_E2E_URL` or `http://localhost:4200`, `locale fr-FR`, projects `edge` and `chrome`, starts `npm run start` unless `HERMES_E2E_URL` is set |

---

## 11. Build, run and deploy

### 11.1 Prerequisites

- Node and npm: the repository pins `npm@10.9.2` (`package.json` `packageManager`) and the Jenkins agent is labelled `node22.16.0-npm10.9.2`. The Docker build stage uses an `ubi9/nodejs-20` image. No `engines` constraint exists.
- npm registry: `README.md` documents `npm config set registry MySecondCompany_arti_arti/artifactory/api/npm/npm` and `npm config set strict-ssl false`. The `Dockerfile` sets the same registry and a corporate proxy.
- A running back end for e2e tests and for any real use (`uvicorn`, default `http://localhost:8000`).

### 11.2 `package.json` scripts

| Script | Command | Purpose |
|---|---|---|
| `start` | `ng serve` | Dev server (default configuration `development`) |
| `build` | `ng build` | Production build (default configuration `production`) into `dist/hermes_front/browser` |
| `watch` | `ng build --watch --configuration development` | Development rebuild on change |
| `test` | `ng test` | Unit tests (Vitest via `@angular/build:unit-test`) |
| `lint` | `ng lint` | ESLint on `src/**/*.ts` and `src/**/*.html` |
| `lint:fix` | `ng lint --fix` | Auto-fix |
| `prepare` | `node scripts/install-hooks.mjs` | Installs git hooks on `npm install` |
| `validate` | `node scripts/validate.mjs` | Full gate: protections, i18n, ESLint, `tsc` app + spec, build, tests |
| `validate:fast` | `node scripts/validate.mjs --fast` | Without build or tests |
| `validate:e2e` | `node scripts/validate.mjs --e2e` | Full gate plus Playwright navigation specs (back end required) |
| `e2e:nav` | `playwright test e2e/navigation` | Navigation e2e |
| `e2e:buttons` | `playwright test e2e/buttons --project=chrome --workers=1` | Button/interaction e2e |
| `e2e:ui` | `playwright test --ui` | Playwright UI mode |
| `e2e:rec` | `playwright codegen --channel=msedge http://localhost:4200` | Record a test |
| `ng` | `ng` | Angular CLI |

Other commands visible in docs/scripts: `node scripts/check-i18n.mjs`, `node scripts/check-protected.mjs`.

### 11.3 Local run

```bash
npm install
npm start            # http://localhost:4200
```

For a working session you also need `public/env.js` (git-ignored; the local copy points to `http://localhost:8000/api`) and the back end started with `app.main serve` (default `127.0.0.1:8000`, `hermes_back/app/main.py`) with `APP_ORIGINS` allowing `http://localhost:4200` (the default, `hermes_back/app/config.py:32`). No Angular dev-server proxy is configured.

### 11.4 Validation gate (`scripts/validate.mjs`)

| Mode | Steps (from the file header and code) |
|---|---|
| `--fast` | protected-files check, i18n check, ESLint on changed `src` files, `tsc` for app and spec |
| `--full` (default) | as fast with ESLint on all of `src`, then `npm run build`, then `ng test --watch=false` |
| `--e2e` | full plus Playwright `e2e/navigation` |

It stops at the first failure. Git hooks: `.githooks/pre-commit` runs `--fast --staged`; `.githooks/pre-push` runs `--full --range`.

### 11.5 Docker (`Dockerfile`) and nginx (`nginx.conf`)

Two-stage image:

1. Build stage: `ubi9/nodejs-20` image from an internal Artifactory host; sets npm proxy/registry, copies `./global-trustedca/ca-bundle.crt` and `./yum.repos.d` (verified: neither path exists in `hermes_front/`, so a build from this folder alone would fail at those `COPY` steps unless the pipeline supplies them); runs `npm install` then `npm run build --loglevel verbose`.
2. Runtime stage: `ubi9/nginx-124`; copies `dist/hermes_front/browser` to `/usr/share/nginx/html`, copies `nginx.conf` to both `/etc/nginx/conf.d/default.conf` and `/etc/nginx/nginx.conf`, `chmod -R 777` on the html directory, runs as user `1001`, exposes `8080`.

`nginx.conf` highlights: listens on 8080; gzip on (level 9, common text types); `client_max_body_size 300M`; `proxy_read_timeout 300s`; `proxy_request_buffering off`; SPA fallback `try_files $uri $uri/ /index.html =404`; `Cache-Control: public, max-age=1M` on all static responses; `.mjs` served as `text/javascript`; a `/healthcheck` location returning `Healthy`. **No reverse proxy to the back end** is defined (the browser calls the API at `apiUrl` directly), and **no security headers** are set.

### 11.6 CI/CD (`Jenkinsfile`)

MyCompany shared-library pipeline (`@Library('ulg-jenkinssharedlibs@master')`). For all branches (and `.*master`) the stages are: `cleanws`, `checkout`, `variabilisation`, `QA Quality Analysis` (Sonar scanner), `Sast Security Analysis` and `Sca Security Analysis` (Checkmarx), `prepareBuildImage`, `buildImage` (OpenShift). Parameters include `APPLICATION_NAME: 'nxixb-hermes-front'`, `MS_TRIGRAMME: 'ixb'`, `ocp_build_size: 'XXL'`, `osaScan: true`. The Jenkinsfile still carries template residue: `CheckmarxTeamFullName` and `applicationXLD` contain the literal `[CIA_CODE]` (the file says "WARNING: CHANGE CIA CODE AND APP NAME"), and `shareLibsByStage` maps `build`, `pytest` and `deployPypi` to Python helpers and uses `Sonar.sonarPy` for the QA stage, although this is an Angular project. The `build`, `pytest` and `deployPypi` stages are not listed in `stagesByBranches`. **No stage runs `npm test`, `npm run lint`, or Playwright** (**Not found in the code**; the Angular build happens inside the Docker build through `npm run build`). A deployment stage is **Not found in the code**: `stagesByBranches` ends at `buildImage`, while `applicationXLD`/`XLD` are present only as parameters.

---

## 12. Testing

### 12.1 Strategy and tooling

| Layer | Tool | Location | Run with |
|---|---|---|---|
| Unit / component | Vitest 4 via `@angular/build:unit-test`, `jsdom`, `TestBed` | `*.spec.ts` next to the source (83 files under `src/`) | `npm test` |
| End to end | Playwright (`@playwright/test`), browsers Edge and Chrome | `e2e/` (13 spec files + `buttons/fixtures.ts`) | `npm run e2e:nav`, `e2e:buttons` |
| Static | ESLint, `tsc` (app + spec), i18n key parity, protected-file check | `scripts/` | `npm run validate[:fast]` |

`AGENTS.md` states: tests live beside the source, "Mock HTTP: `providers` with test doubles, never network interception", and coverage should include initialization, state transitions, validation logic and service behavior. There is no standalone `vitest.config.ts` (the Angular builder runs Vitest). No coverage tool or threshold is configured for the front end (**Not found in the code**).

### 12.2 Existing tests

Unit specs (`src/**/*.spec.ts`, 83 files) cover, among others:

- App shell and auth: `app.component.spec.ts`, `login.component.spec.ts`, `components/sso/sso.spec.ts`, `services/auth-guard.spec.ts`, `services/authenticate.spec.ts`, `services/session-coordinator.spec.ts`, `core/session-interceptor.spec.ts`, `services/draft-registry.spec.ts`, `services/encrypted-draft-store.spec.ts`, `services/navigation-url.spec.ts`, `services/url-state.service.spec.ts`, `services/local-storage.spec.ts`, `services/alert.spec.ts`.
- Core: `core/api.spec.ts` (rule-activity call), `core/assistant-api.spec.ts`, `core/chat-context.spec.ts`, `core/categorization-expression.spec.ts`, `core/link.service.spec.ts`, `core/hermes-title-strategy.spec.ts`, `core/toast.service.spec.ts`, `core/execution-rules-source.spec.ts`, `core/mapping-correction.spec.ts`, `core/api/sources-api.service.spec.ts`.
- Features: controls list/detail/store/history/section-setting-results, executions list/detail/rows-grid/rerun, categorization evaluations (logic, panel, view, bulk-by-filter, full-export), disposition (panel, dossier, decision view, evidence), audit sub-components, ML admin (component, API, guard), user profiles admin.
- Wizard and loader: `controle-creation` component, stepper, steps (actions, ingestion, naming, rules, transformation), service, `control-serializer`; loader page, config panel, dataset rail, excel grid, schema tree, and the four loader services.
- Shared: assistant panel, breadcrumb service, categorization rules panel, execution chat, mapping-correction panel and draft store, session lock overlay, markdown pipe, toast.

Counts measured: 83 spec files in `src`, 13 in `e2e` (`buttons/`: categorization-ast, controls-buttons, dashboard-buttons, executions-buttons, mapping-correction, row-audit, rules-source, shell-buttons; `navigation/`: categorization-ml, n1, n2, n3, smoke). The e2e specs intercept `/env.js` in several files (`categorization-ast`, `mapping-correction`, `row-audit`).

### 12.3 Observations

- Verified by listing spec file names: **no spec file exists** for `controller-workboard`, `manager-overview`, `dashboard-status-pill`, `analytics-page` and the five `analytics-*` chart/card components, `breadcrumb.component` (the service has one), `period-selector`, `role-switch`, `spinner`, `status-badge`, `empty-state`, `node-timeline`, `particle-field`, `language-switcher`, `rule-suggestion-chat`, `audit-data-preview`, `audit-rules-panel`, `dashboard-api.service.ts`. Specs do exist for `home.component`, `execution-detail`, `user-profiles-admin`, `not-found`, `login`, `sso`.
- `markdown.pipe.spec.ts` covers tables and `<script>` escaping but not the `<pre>` passthrough documented in section 7.6.
- `controls-list.spec.ts.bak` is a leftover backup beside the live spec.
- `README.md` still says tests use Karma (outdated).
- Whether the suite currently passes was **not executed** for this document.

---

## 13. Known limitations and technical debt

Items are grouped by severity. Each cites its evidence.

### 13.1 Functional defects

| # | Issue | Evidence |
|---|---|---|
| 1 | **Control creation posts to a non-existent route** (`/api/controles`; back end serves `POST /api/controls` with a different body shape). | 9.3 #1 |
| 2 | **Dead redirects**: `AuthGuard` sends unauthorized users to `/forbidden` and the empty-state button in `controls-list.html:21` links to `/atelier`; neither route exists, both resolve to the 404 page. | `services/auth-guard.ts:35`, `controls-list.html:21`, `app.routes.ts` |
| 3 | **"Excel export" of the manager dashboard** opens a JSON endpoint through a relative URL. | `manager-overview.component.ts` |
| 4 | **Menu duplicates and non-functional items**: "Reports" and "Analytics" both navigate to `/analytics`; the "Team" button and the notification bell have no action; the ML admin page and the data loader have no menu entry. | `home.component.ts/html` |
| 5 | **Alert service is a stub** that only logs to the console (TODO in file). | `services/alert.ts:8` |
| 6 | **`ManagerOverviewComponent.onAlertAction`** navigates to `/controls/:control_id` in all three branches (`judge`, `rerun`, `open`). | `manager-overview.component.ts` |
| 7 | **Hidden feature**: `FullExport` is imported but its template usage is commented out ("masque temporairement"). | `evaluation-view.html:68`, `full-export.ts` |
| 8 | **Unused wizard steps**: `StepRulesComponent` and `StepTransformationComponent` are not mounted; the transformation step's SQL generation is a `setTimeout(1500)` stub. The serializer then drops `code`, `family`, `criticality`, `frequency`, `scheduling` and action configs, so a number of wizard inputs have no effect on what is created. | `controle-creation/` |
| 9 | **Hard-coded owner list** in the wizard (comment: should come from `/api/users`). | `controle-creation.service.ts` |
| 10 | **Hard-coded default period in back end**: the controller dashboard defaults `period` to `2026-09`. | `hermes_back/app/api/dashboard.py:109` |

### 13.2 Security

| # | Issue | Evidence |
|---|---|---|
| 1 | **Stored/reflected XSS path in `MarkdownPipe`** (`<pre>` passthrough, trusted HTML) on chat content (reproduced). Fix idea: escape the passthrough branch or mark only generated blocks (for example generate and later swap placeholders) and add a regression test. | 7.6 |
| 2 | **CSRF header not sent on most `Api` writes**; back-end CSRF dependencies exist only on auth/session/ML/assistant routers. Cookies are `SameSite=None` outside local mode, so the `Origin` middleware is the main protection for the other writes. | 7.5 |
| 3 | **Runtime `env.js` cached for a month** (`Cache-Control: public, max-age=1M` applies to `/env.js`), and `window.env` can carry a `secret` and `GPApiKey` that become public to every user. `GPApiKey` is not used by the front. | `nginx.conf:61`, `environment.ts` |
| 4 | **No CSP / security headers** in `nginx.conf`. | `nginx.conf` |
| 5 | **Verbose console logging** in `AuthGuard` (URL and role claim) in all environments. | `services/auth-guard.ts` |
| 6 | **`GET /api/logs`** is protected by API key only if `NXIXB_GP_API_KEY` is set; otherwise open (documented in the back end). Not used by the front. | `hermes_back/app/api/logs.py:26-29` |
| 7 | **`chmod -R 777`** on the nginx html directory in the image. | `Dockerfile:57-59` |

### 13.3 Convention and architecture debt

| # | Issue | Evidence |
|---|---|---|
| 1 | **Direct `HttpClient` in components** (`StepLogicComponent`, `Sso`) despite the ESLint ban and the `AGENTS.md` rule. | `step-logic.component.ts:31`, `sso.ts:34` |
| 2 | **`OnPush` missing** on `ControlsList`, `ControlDetail`, `ExecutionChat`, `RuleSuggestionChat`, `LoginComponent`, `HermesMark`, `LanguageSwitcher`, `ParticleField`, `Breadcrumb`, `EmptyState`, `NodeTimeline`, `StatusBadge`. Existing violations are baselined in `eslint-suppressions.json`. | component files, `eslint.config.js` |
| 3 | **Two competing token systems** (SCSS `_charte.scss` and CSS variables) with diverging values; mixed use of both. | 8.1 |
| 4 | **Large files**: `control-detail.ts` (2,034 lines, 86,655 bytes), `control-detail.html` (2,231 lines, 108,313 bytes), `control-detail.store.ts` (1,186 lines, 47,176 bytes) that mirrors many `ControlDetail` methods (duplicated logic; upload uses chunked in the store and non-chunked in the component), `api.ts` (113 methods), `models.ts` (~1,500 lines), `styles.scss` (1,016 lines, includes legacy `.app-header` rules). | file sizes |
| 5 | **Duplicate model names** (`ControlRule`, `ControlDefinition`) in two files with different shapes. | 6.6 |
| 6 | **Duplicate formatting logic**: `core/format.ts` (hard-coded French) duplicates the i18n pipes; `ControleCreationService.canAdvance` and `isStepValid` repeat the same checks. | `core/format.ts`, wizard service |
| 7 | **Dead code**: unused `Api`/`SourcesApiService`/`DashboardApiService` methods (9.3 #3); `roleGuard`; `HomeComponent.navKeys/navIcons/active/select()`; `dev-sync` build configuration; `ngx-build-plus` dependency; `GPApiKey`, `isProd`, `sharepointUrl` env fields. | 6.2, 9.3, 10.1 |
| 8 | **Inconsistent naming**: files with and without `.component` suffix; `app-` and `hermes-` selector prefixes; `$` suffix used by some services only. | 3.3 |
| 9 | **Case-variant duplicate i18n namespaces**: `assistant` and `ASSISTANT`, `audit` and `AUDIT` coexist at the top level. | `public/i18n/en.json` |
| 10 | **Hard-coded French strings outside i18n**: `BreadcrumbService` labels, `PeriodSelectorComponent`, `SessionLockOverlayComponent`, `NodeTimeline.description()`, `core/format.ts` labels, `AuditRulesPanelComponent` operator labels, parts of `CategorizationRulesPanel`, `StepRules` operator labels, month names in analytics and the manager overview, several control-detail labels ("Configuration", "Historique", "Occurrences", "KURE"). | grep and component reads |
| 11 | **Encoding artifacts**: some files (for example `credentials.interceptor.ts`, `session-interceptor.ts`, `session-coordinator.ts`, parts of `control-detail.html`) contain mojibake in comments and log strings (UTF-8 text re-encoded as Latin-1). | file reads |
| 12 | **Stale documentation**: `README.md` (says Karma and `ng e2e`; the code uses Vitest and Playwright); `GEMINI.md` (routing table `GEMINI.md:60-67` lists 5 routes and says `**` redirects to `/login`, while the real fallback redirects to `/404` and many routes are missing; it also describes a 5-step wizard); `AGENTS.md:103` ("Wizard 5 etapes", while 4 steps are mounted). | doc files vs `app.routes.ts` and `controle-creation.component.html` |
| 13 | **Repository hygiene**: stray files in `hermes_front/` (`tatus` containing a `git branch` listing, `debug.log` with crashpad errors, `Section_Setting_Controls.morph`, `front_*.png`, `controls-list.spec.ts.bak`). | file listing |
| 14 | **Dockerfile depends on files not in the repo** (`global-trustedca/ca-bundle.crt`, `yum.repos.d`), disables TLS verification for npm (`strict-ssl false`), and the same `nginx.conf` is copied to two destinations. | `Dockerfile` |
| 15 | **CI gaps**: no unit-test, lint or e2e stage in the Jenkinsfile; template placeholders (`[CIA_CODE]`) and Python stage mappings remain. | 11.6 |
| 16 | **Env substitution undocumented in the repo**: placeholders in `env.template.js` have no visible substitution step. | 10.1 |
| 17 | **`ManagerOverview`/`AnalyticsPage` date labels** use fixed `fr-FR`/`MONTHS_FR` regardless of the selected UI language. | component reads |

### 13.4 Markers found by search

A search for `TODO|FIXME|HACK|XXX|@deprecated` in non-spec source found a single real marker: `src/app/services/alert.ts:8` (`TODO: Replace console.warn with a proper snackbar/toast component (e.g. Angular Material MatSnackBar)`), which also suggests a library the project does not use. Deprecated Angular APIs: **Not found in the code** by this search (no systematic deprecation audit was run).

