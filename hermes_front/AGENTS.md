# Hermes front — working conventions

Functional spec: `FRONTEND.md` (describes every screen, service and endpoint). Visual reference:
`images/front_template_other_laptopt/*.jpeg` (photos of the target UI). Back-end contract:
`../hermes_back/app/api/*.py` and `../hermes_back/app/api/schemas.py`, `../hermes_back/app/schemas/*.py`.
Section 13 of `FRONTEND.md` lists defects of the previous front: **fix them, never reproduce them**.
Product context (users, purpose, laptop-only): `PRODUCT.md`. Visual system and its named rules: `DESIGN.md`
(the CSS variables in `src/styles.scss` stay the source of truth for token values).

## Stack and code style

- Angular 21, standalone components, zoneless, signals (`signal`, `computed`, `effect`, `input()`,
  `output()`, `model()`), `inject()`, built-in control flow (`@if`, `@for`, `@switch`).
- `changeDetection: ChangeDetectionStrategy.OnPush` on every component. No NgModule, no
  `BehaviorSubject`/`ReplaySubject`, no `any` unless unavoidable.
- Forms: `ReactiveFormsModule` for real forms, plain signals for small inline edits.
- Prettier style: 2 spaces, single quotes, width 100. Comments only for the non-obvious "why".
- Files `kebab-case`; selectors prefixed `app-` or `hermes-`.

## HTTP

- Components never inject `HttpClient`. Use `Api` (`src/app/core/api.ts`), `DashboardApiService`,
  `SourcesApiService` (`src/app/core/api/`). Generic methods (`<T = Json>`) expect the caller's type.
- An endpoint missing from those facades goes in a service **inside your own feature folder**.
- Credentials, CSRF (`X-CSRF-Token` on every write) and 401 handling are done by interceptors.
- Downloads: `saveBlob(blob, name)` from `core/api.ts`.
- Errors: per component, with an `error` signal and an i18n message; 409/422 `detail` shown when useful.

## Shared building blocks (do not edit; reuse)

- Global CSS (`src/styles.scss`): `.page`, `.page-head`, `.card`, `.card-head`, `.card-interactive`,
  `.btn` (`-primary`, `-ghost`, `-danger`, `-sm`, `-icon`), `.link-btn`, `.pill-group`/`.pill`
  (`.active`, `.solid`), `.segmented`, `.tabs`/`.tab`, `.chip` (`-ok`, `-ko`, `-warn`, `-info`,
  `-violet`, `-solid`, `-outline-ko`), `.dot`, `.table-wrap`/`.table`, `.kv`, `.field`, `.input`,
  `.form-grid`, `.filters`, `.field-error`, `.kpi`/`.kpi-icon`/`.kpi-value`/`.kpi-label`, `.empty`,
  `.panel-error`, `.panel-warn`, `.dropzone`, `.overlay` + `.drawer` / `.modal` (with `-head`,
  `-body`, `-foot`), `.fab`, `.eyebrow`, `.mono`, `.muted`, `.row`, `.spacer`, `.truncate`,
  `.sr-only`, `.animate-fade-in-up`. Tokens are CSS variables (`--violet-*`, `--ink`, `--text`,
  `--muted`, `--ok`/`--ko`/`--warn` + `-bg`, `--radius*`, `--shadow*`, `--font-*`).
  Component SCSS may `@use 'src/styles/charte' as c;` for `c.below($bp)`, `c.glass`, `c.eyebrow`.
- `<hermes-icon name="…" [size]="16" />` (`shared/icon.component.ts`, see `ICONS` for names).
- `<hermes-empty-state icon title message>`, `<app-spinner [overlay]>`, `<hermes-status-badge status>`,
  `*hasRole="['manager','admin']"`, `<app-hermes-mark [size]>`.
- Pipes (`shared/format.pipes.ts`, spread `...FORMAT_PIPES` in `imports`): `formatCell`,
  `formatLabel`, `formatSource`, `hDate`, `hDateTime`, `hNumber`, `hDuration`, `hBytes`.
- Services: `ToastService.show(key, ok)`, `BreadcrumbService.setCustomCrumbs([...])`,
  `Identity.author()`, `PeriodService.period()`, `ViewModeService.mode()`, `AuthService.role()/isCcc()/isDatr()`,
  `UrlStateService`, `DraftRegistry.register(handler)`, `SessionCoordinator.clearDraft(type)`.

## i18n

- Every visible string goes through `TranslatePipe`. Files: `public/i18n/en/<area>.json` and
  `public/i18n/fr/<area>.json`, identical key sets, one top-level namespace per area
  (e.g. `"DASHBOARD": {…}`). `core.json` holds `COMMON`, `STATUS`, `NAV`, `TABS`, `ROLES`,
  `TOPBAR`: reuse those keys. Dates/numbers follow the UI language (pipes above).

## Mock back end

- `window.env.mock = true` (in `public/env.js`) makes `core/mock/mock.interceptor.ts` answer API calls.
- Add routes only to your area file `src/app/core/mock/mock-<area>.ts`. Anchor regexes (`/^…$/`).
  Return a value (200) or `reply(status, body)` / `fail(status, detail)`.
- Shared fixtures (`core/mock/fixtures.ts`): `MOCK_CONTROLS`, `MOCK_EXECUTIONS`, `MOCK_USER`,
  `MOCK_PEOPLE`. Response shapes must match the back-end schemas. Fictional people only.

## Checks

- Type-check (templates included): `npx ngc -p tsconfig.app.json --noEmit`.
- Unit tests (Vitest): `npx ng test --watch=false`. Specs live beside the source; write them for
  non-trivial pure logic (parsers, diff, validation, mapping).
- Accessibility: real `<button type="button">`, labelled inputs, `role="dialog" aria-modal="true"`
  plus `cdkTrapFocus` (`@angular/cdk/a11y`) for drawers and modals, Escape closes them.
