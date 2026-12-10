# Product

<!-- impeccable:product-schema 1 -->

> Provenance: written on 2026-12-10 without an interview, at the owner's request ("do it all yourself").
> Every fact below is **inferred from the repository** (`FRONTEND.md`, `AGENTS.md`,
> `../hermes_back/BACKEND.md`, routes, i18n files, mock fixtures), except the laptop-only
> constraint, which the owner stated. Lines marked **[to confirm]** are
> the ones a wrong guess would cost the most; correct them and delete this note.

## Platform

web

## Users

- **Controller** (first line of defence, "LOD 1.2"): owns a set of financial data controls for the
  monthly closing. Launches a control run, reads the result, and records a judgement on each anomaly
  (accepted / rejected / to follow) with a comment and evidence. Works on a laptop, in long
  sessions, under closing deadlines.
- **Manager**: follows the closing for a team: which controls are done, late, blocked or waiting for
  a judgement, who is overloaded, which milestones are at risk. Can view the app as a controller.
- **Admin**: also manages the ML categorization pipeline and users' business profiles.
- **CC&C and DATR reviewers** (business profiles, not roles): review category proposals line by line
  on the `manual_entries_categorization` control.

Primary user is the controller **[to confirm]**. All users are internal employees signed in through
corporate SSO. Nobody uses this product casually or for the first time without a colleague nearby
**[to confirm]**.

## Product Purpose

Hermes automates financial data controls and keeps the proof. A control is a versioned definition:
which source files to ingest, how to transform them, which rules judge each row (ok / ko / pending),
and which action follows (Excel or PDF report). Hermes runs it, shows the anomalies, and records who
judged what, when and why.

Success is a closing where every control due in the period has run, every anomaly carries a recorded
judgement, and an auditor can replay how each result was produced.

## Positioning

The judgement and its evidence live next to the row that triggered them, on a versioned control whose
every run can be audited step by step (sources, rules, timeline, AI detail). A spreadsheet macro or a
generic BI dashboard can detect the anomaly; it cannot hold the audit trail.

## Operating Context

- Monthly accounting closing. A global period selector in the top bar scopes most screens.
- Source data arrives as Excel, CSV, SQLite or EasyMorph `.dset` files, loaded by the user or picked
  from saved dataset descriptors.
- Results leave as Excel workbooks and PDF/DOCX reports. Excel import/export is part of the review
  loop for categorization.
- Sessions lock after inactivity and can be resumed; unsaved work is kept as encrypted drafts.
- An AI assistant answers questions about a run, proposes rules and helps with SQL. It is an aid:
  the human judgement is what gets recorded.
- Four controls ship today: `manual_entries_categorization`, `od_data_generation`,
  `section_parameterization`, `section_setting`.

## Capabilities and Constraints

- Angular 21, standalone, zoneless, signals, `OnPush` everywhere. No UI kit: global CSS classes and
  CSS-variable tokens in `src/styles.scss`, hand-drawn inline SVG charts, a local icon component.
  See `AGENTS.md` for the working conventions; they are binding.
- Bilingual French / English. Every visible string goes through i18n with identical key sets in
  `public/i18n/en/*.json` and `public/i18n/fr/*.json`. Dates and numbers follow the UI language.
- Role is resolved by the server (`admin > manager > controller`); the front only hides UI.
- Mock mode (`window.env.mock = true`) serves fixtures from the front, so every screen runs without a
  back end.
- Domain vocabulary to keep stable: control, execution (run), occurrence, rule, version (champion),
  anomaly, KO / OK, judgement (disposition): accepted / rejected / to follow, evidence, closing,
  period, milestone, dry run.
- Known functional gaps are listed in `FRONTEND.md` section 13. They are defects to fix, not
  behaviour to preserve.
- **Laptop only** (confirmed by the owner, 2026-12-10). The product is not used on phones. Design
  for laptop widths (roughly 1280 to 1920 px); do not spend effort on phone layouts or touch
  targets.

## Brand Commitments

- Name: **Hermes**, with the tag "LOD 1.2". Mark: the `app-hermes-mark` component and the favicon.
- Company names are anonymized in this repository (`MyCompany`, `MySecondCompany`). Never reintroduce
  a real company name in code, copy or docs.
- Voice: plain, precise, professional. Controls name their action; errors name the problem and the
  way out. No jokes, no marketing tone.
- Fictional people only in fixtures and examples.

## Evidence on Hand

- Functional spec of every screen, service and endpoint: `FRONTEND.md`.
- Back-end contract: `../hermes_back/BACKEND.md`, `../hermes_back/app/api/*.py`.
- Mock fixtures covering every area: `src/app/core/mock/`.
- `AGENTS.md` cites photos of a target UI under `images/front_template_other_laptopt/`; that folder
  is **not in this checkout**. Do not invent what it shows.
- No user research, usage analytics, or accessibility audit was found. Do not fabricate any.

## Product Principles

1. **The judgement is the product.** Every screen should shorten the path from "something is KO" to
   a recorded, justified decision.
2. **Nothing happens silently.** Runs, saves, imports and failures always say what happened and what
   to do next; a result that cannot be trusted is worse than no result.
3. **Auditable by construction.** Who, when, which version, which sources: visible where the decision
   is, never reconstructed from memory.
4. **Dense, not crowded.** Controllers read tables all day. Show the data; keep chrome, colour and
   motion for state.
5. **The AI proposes, the human decides.** Suggestions are labelled as such and never applied without
   an explicit action.

## Accessibility & Inclusion

Required by `AGENTS.md`: real `<button type="button">` elements, labelled inputs,
`role="dialog" aria-modal="true"` with a focus trap on drawers and modals, Escape closes them.
Working target: WCAG 2.1 AA (contrast 4.5:1 for text, visible focus, full keyboard operation)
**[to confirm]**: no formal standard is stated in the repository.
