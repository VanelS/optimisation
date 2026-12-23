---
name: Hermes
description: A calm, violet-tinted ledger for people who sign off financial controls.
colors:
  aubergine-violet: "#5b2188"
  ledger-violet: "#7a35b0"
  signal-violet: "#8b46d6"
  iris-violet: "#a864e8"
  orchid-mist: "#d6a8f2"
  lilac-haze: "#e7dbf6"
  lavender-wash: "#f1e9fa"
  midnight-plum: "#2b0f4d"
  action-deep: "#3b137a"
  action-bright: "#6a2bd0"
  mark-cyan: "#19b6d6"
  ink: "#1a1326"
  text: "#2d2640"
  body: "#4f475f"
  muted: "#6b6180"
  label: "#463a57"
  canvas-lavender: "#f6f3fb"
  surface: "#ffffff"
  surface-alt: "#faf8fd"
  glass: "rgba(255, 255, 255, 0.66)"
  glass-strong: "rgba(255, 255, 255, 0.82)"
  glass-border: "rgba(255, 255, 255, 0.9)"
  hairline: "#ece6f5"
  hairline-violet-soft: "rgba(91, 33, 136, 0.14)"
  hairline-violet-mid: "rgba(91, 33, 136, 0.22)"
  row-hover: "#f8f4fd"
  neutral-tint: "#f1eef6"
  ok: "#166f41"
  ok-bg: "#e6f4ed"
  ok-border: "#bfe3cf"
  ko: "#b33426"
  ko-bg: "#fcebee"
  ko-border: "#f3c0c9"
  warn: "#8f5300"
  warn-bg: "#fff4e0"
  warn-border: "#f5d9a8"
  info: "#2560c4"
  info-bg: "#e8f0fd"
typography:
  display:
    fontFamily: "'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  headline:
    fontFamily: "'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "18px"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  title:
    fontFamily: "'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  metric:
    fontFamily: "'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.1
    fontFeature: "'tnum'"
  body:
    fontFamily: "'Hanken Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  ui:
    fontFamily: "'Hanken Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1
  caption:
    fontFamily: "'Hanken Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "'Hanken Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "11px"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "0.06em"
  label-mono:
    fontFamily: "'IBM Plex Mono', ui-monospace, 'SF Mono', Menlo, Consolas, monospace"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: 1.5
    letterSpacing: "0.08em"
rounded:
  sm: "8px"
  md: "10px"
  lg: "14px"
  xl: "18px"
  full: "9999px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "20px"
  space-6: "24px"
  space-8: "32px"
  space-10: "40px"
components:
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.ui}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "34px"
  button-hover:
    backgroundColor: "{colors.lavender-wash}"
    textColor: "{colors.text}"
  button-primary:
    backgroundColor: "{colors.action-deep}"
    textColor: "{colors.surface}"
    typography: "{typography.ui}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "34px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.body}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "34px"
  button-ghost-hover:
    backgroundColor: "{colors.lavender-wash}"
    textColor: "{colors.body}"
  button-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ko}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "34px"
  button-danger-hover:
    backgroundColor: "{colors.ko-bg}"
    textColor: "{colors.ko}"
  button-sm:
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "28px"
  button-icon:
    rounded: "{rounded.md}"
    padding: "0"
    width: "34px"
    height: "34px"
  fab:
    backgroundColor: "{colors.action-deep}"
    textColor: "{colors.surface}"
    rounded: "{rounded.full}"
    padding: "0 18px"
    height: "40px"
  card:
    backgroundColor: "{colors.glass}"
    textColor: "{colors.text}"
    rounded: "{rounded.lg}"
    padding: "20px"
  chip:
    backgroundColor: "{colors.neutral-tint}"
    textColor: "{colors.body}"
    rounded: "{rounded.full}"
    padding: "0 8px"
    height: "22px"
  chip-ok:
    backgroundColor: "{colors.ok-bg}"
    textColor: "{colors.ok}"
  chip-ko:
    backgroundColor: "{colors.ko-bg}"
    textColor: "{colors.ko}"
  chip-warn:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
  chip-info:
    backgroundColor: "{colors.info-bg}"
    textColor: "{colors.info}"
  chip-violet:
    backgroundColor: "{colors.lavender-wash}"
    textColor: "{colors.aubergine-violet}"
  chip-solid:
    backgroundColor: "{colors.action-deep}"
    textColor: "{colors.surface}"
  pill:
    backgroundColor: "transparent"
    textColor: "{colors.body}"
    typography: "{typography.ui}"
    rounded: "{rounded.full}"
    padding: "0 14px"
    height: "30px"
  pill-active:
    backgroundColor: "{colors.lavender-wash}"
    textColor: "{colors.aubergine-violet}"
  segmented-option:
    backgroundColor: "transparent"
    textColor: "{colors.muted}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "28px"
  segmented-option-active:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
  tab:
    backgroundColor: "transparent"
    textColor: "{colors.body}"
    typography: "{typography.ui}"
    padding: "0 12px"
    height: "38px"
  tab-active:
    textColor: "{colors.ledger-violet}"
  input:
    backgroundColor: "rgba(255, 255, 255, 0.85)"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "38px"
  table-header:
    backgroundColor: "rgba(250, 248, 253, 0.7)"
    textColor: "{colors.muted}"
    typography: "{typography.label}"
    padding: "10px 12px"
  table-cell:
    textColor: "{colors.text}"
    padding: "10px 12px"
  table-row-hover:
    backgroundColor: "{colors.row-hover}"
  kpi-icon:
    rounded: "{rounded.md}"
    size: "38px"
  panel-error:
    backgroundColor: "{colors.ko-bg}"
    textColor: "{colors.ko}"
    rounded: "{rounded.md}"
    padding: "12px 16px"
  panel-warn:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
    rounded: "{rounded.md}"
    padding: "12px 16px"
  dropzone:
    textColor: "{colors.body}"
    rounded: "{rounded.lg}"
    padding: "24px"
  drawer:
    backgroundColor: "{colors.surface}"
    width: "min(560px, 100vw)"
    padding: "20px"
  modal:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.xl}"
    width: "min(640px, calc(100vw - 32px))"
    padding: "20px"
  toast:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "12px 18px 12px 34px"
  nav-item:
    backgroundColor: "transparent"
    textColor: "{colors.body}"
    rounded: "{rounded.md}"
    padding: "0 10px"
    height: "36px"
  nav-item-active:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.aubergine-violet}"
  sidebar:
    backgroundColor: "rgba(255, 255, 255, 0.5)"
    width: "212px"
    padding: "18px 12px 14px"
  topbar:
    backgroundColor: "rgba(255, 255, 255, 0.45)"
    height: "58px"
---

<!-- The Creative North Star name ("The Closing Ledger") and the descriptive colour names below were chosen without an interview, at the owner's request. They are open to revision; token values are extracted from the shipped code and are not. -->

# Design System: Hermes

## Overview

**Creative North Star: "The Closing Ledger"**

Hermes is a calm, violet-tinted ledger for people who sign off financial controls. Soft lavender surfaces recede, and colour is spent on state (OK / KO / pending / to judge) and on the one primary action of a screen. The voice is precise, quiet and trustworthy: an operate-mode product UI read for hours during a monthly closing, on a laptop.

The system is dense but not crowded. Body text sits at 14px, controls and table cells at 13px, and tables carry the page. Chrome is compact and restrained: 34px buttons, 38px inputs, 22px chips, a 58px top bar and a 212px sidebar that collapses to 72px. Every screen is built from one set of global classes and CSS-variable tokens in `src/styles.scss`; there is no UI kit, no chart library, and charts are hand-drawn inline SVG.

Depth is a hybrid and is recorded here as the incumbent system: translucent "glass" cards (white at 66% with a 14px backdrop blur) float over a fixed lavender radial-gradient canvas, held by soft violet-tinted ambient shadows. Drawers and modals, where the user decides, are opaque white.

**Key Characteristics:**
- One violet family for brand, selection and action; green, red, amber and blue reserved for state.
- Glass cards over a fixed lavender canvas, opaque surfaces for dialogs.
- Three type families with fixed jobs: Schibsted Grotesk for headings and metrics, Hanken Grotesk for everything read or clicked, IBM Plex Mono for identifiers and small uppercase labels.
- Compact controls: 10px radius on controls, 14px on cards, full pills for chips.
- State is always written out in text, never carried by colour alone.
- Laptop only, roughly 1280 to 1920 px wide.

## Colors

A single violet hue runs from near-black plum to a pale wash and tints every neutral; four status hues are the only other colours in the interface.

### Primary
- **Deep Aubergine Violet** (`aubergine-violet`, CSS `--violet-800` / `--primary`): the brand colour. Active nav text, active pill text, violet chips, the favicon tile, and the start of the brand gradient.
- **Ledger Violet** (`ledger-violet`, `--violet-700` / `--accent`): links, link buttons, the active tab and its 2px underline, active nav icons, the "running" status and the spinner.
- **Signal Violet** (`signal-violet`, `--violet-600`): the focus colour. Focus outline, focused input border, active pill border, dropzone hover border, and the end of the brand gradient.
- **Iris Violet** (`iris-violet`, `--violet-500`): a lighter series colour in charts.
- **Orchid Mist** (`orchid-mist`, `--violet-300`): hover borders on buttons and interactive cards, the secondary segment of two-part bars.
- **Lilac Haze** (`lilac-haze`, `--violet-100`): text selection.
- **Lavender Wash** (`lavender-wash`, `--violet-50`): the universal hover and selected tint (buttons, pills, selected rows, violet chips) and the 3px focus ring on inputs.
- **Midnight Plum** (`midnight-plum`, `--violet-900`): the darkest violet, used as the tone of "total" KPI icons and in shadow tints.
- **Action Deep** and **Action Bright** (`action-deep` to `action-bright`, CSS `--grad-deep`, 135 degrees): the action gradient. Primary button, floating action button, solid chips, solid active pills and segments, the user avatar, and the user's own chat bubbles.

### Secondary
- **Mark Cyan** (`mark-cyan`, `--cyan`): the spark in the Hermes mark and favicon. It does not appear in interface chrome.

### Neutral
- **Ink** (`ink`): headings, input text, KPI values, and the toast background.
- **Text** (`text`): default body and table-cell text.
- **Body** (`body`): secondary text, ghost buttons, inactive tabs, pills and nav items, neutral chips.
- **Muted** (`muted`): captions, sub-titles, table headers, inactive icons.
- **Label** (`label`): form field labels.
- **Canvas Lavender** (`canvas-lavender`, `--bg-app`): the app background under three fixed radial lavender gradients.
- **Surface** (`surface`): opaque white for drawers, modals, default buttons and the active nav item.
- **Surface Alt** (`surface-alt`): faint lavender-white for table header bands and nested tables.
- **Glass**, **Glass Strong**, **Glass Border** (`glass`, `glass-strong`, `glass-border`): the translucent whites of cards and their 1px edge.
- **Hairline** (`hairline`, `--border`): dividers, table rows, input borders. **Hairline Violet Soft / Mid** (`--border-soft`, `--border-mid`): violet-alpha borders; the mid one outlines default buttons and the dropzone.
- **Row Hover** (`row-hover`) and **Neutral Tint** (`neutral-tint`, `--neutral-bg`): table row hover, and the fill of neutral chips and empty tracks.

### Status
- **Settled Green** (`ok` on `ok-bg`, edge `ok-border`): succeeded, done, OK, valid.
- **Ledger Red** (`ko` on `ko-bg`, edge `ko-border`): failed, KO, late, invalid, destructive actions and error panels.
- **Pending Amber** (`warn` on `warn-bg`, edge `warn-border`): queued, pending, to judge, unsaved changes, warning panels.
- **Notice Blue** (`info` on `info-bg`): informational chips only.

### Named Rules
**The State Spends Colour Rule.** Green, red, amber and blue mean a state and nothing else. Everything that is not a state is violet or a violet-tinted neutral.

**The Never Colour Alone Rule.** A status is always written in text next to its colour. Status badges pair an icon, a translated label and a tone; chips and dashboard pills pair a label with a tint, often with a dot or icon.

**The Two Gradients Rule.** The action gradient (`--grad-deep`) marks the single primary action of a view, the solid selected state of a toggle, solid "new" counters, and the user's own identity (avatar, own chat bubble). The brand gradient (`--grad-brand`) fills progress: bars, meters and completed timeline nodes. Neither is used as decoration or as a background for content.

**The 4.5 Rule.** Muted text (`muted`) holds at least 4.5:1 on every surface it sits on (5.25 on the canvas, 4.6 at the darkest point of the canvas gradient, 5.0 on `neutral-tint`, 4.9 on `lavender-wash`, 5.8 on white), and each status foreground holds at least 5.1:1 on its own `-bg` tint. A new tint or text colour must clear 4.5:1 before it ships.

## Typography

**Display Font:** Schibsted Grotesk (with -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif)
**Body Font:** Hanken Grotesk (with the same system fallbacks)
**Label/Mono Font:** IBM Plex Mono (with ui-monospace, SF Mono, Menlo, Consolas)

**Character:** Two closely related grotesques keep the page quiet: Schibsted carries headings and big numbers with slightly tight tracking (-0.01em), Hanken carries everything that is read or clicked. Plex Mono is the ledger's typewriter: identifiers, technical names and small uppercase labels.

### Hierarchy
- **Display** (700, 28px, -0.01em): the page title, one `h1` per screen. Detail pages drop it to 24px; the sign-in screen raises it to 30px.
- **Headline** (600, 18px): `h2` section and card headings.
- **Title** (600, 15px): `h3` headings inside cards, drawers and modal heads.
- **Metric** (700, 22px, line-height 1.1, tabular figures): KPI values.
- **Body** (400, 14px, line-height 1.5): default text.
- **UI** (500, 13px, line-height 1): buttons, pills, tabs, nav items (13.5px in the sidebar); 13px at regular weight is also the size of table cells, inputs, key/value lists and panels. Primary buttons go to 600.
- **Caption** (400, 12px): sub-titles under headings, KPI labels, back links, small buttons, search input; at 600 it is the form field label.
- **Label** (600, 11px, 0.06em, uppercase): table column headers. Chips use 11px at 500 without uppercase.
- **Label Mono** (500, 11px, 0.08em, uppercase; 0.1em in the sidebar): sidebar group titles, filter-group labels, and the small uppercase heading of a card section when that heading is the section's only title.

### Named Rules
**The Eleven Pixel Floor Rule.** No text is smaller than 11px. Every global class bottoms out at 11px (chips, table headers, mono labels); nothing new may go below it.

**The Mono Is Data Rule.** IBM Plex Mono is for things a user might copy or compare: control ids, column names, versions, technical chips. Numbers in tables and KPIs use tabular figures (`font-variant-numeric: tabular-nums`) and right alignment so columns can be scanned vertically.

## Layout

The shell is a two-column grid filling the viewport: a sidebar (212px, 72px when collapsed, animated over 0.25s) and a main column made of a 58px top bar and a scrolling canvas. The canvas pads 26px on top, a fluid `clamp(24px, 1.667vw, 40px)` on the sides and 96px at the bottom so floating buttons never cover the last table rows. Pages are fluid: there is no maximum content width, except the control-creation wizard which holds 780px.

A page is a vertical stack with a 20px gap: a page head (title and sub-title on the left, actions on the right), then cards. Inside pages, layouts are equal-column grids of `minmax(0, 1fr)` tracks (two and three columns most often, up to six for KPI rows) and a two-column form grid with a 16px by 20px gap. Spacing follows a 4px scale (4, 8, 12, 16, 20, 24, 32, 40): 20px is the card padding and page rhythm, 16px the gap between a card head and its body, 12px the default inline gap, 6px the gap inside a control. Stacking order is fixed: top bar 20, floating action 800, overlay 900, drawer and modal 901, toast 1000.

**The Laptop Canvas Rule.** Hermes is designed for laptop widths, about 1280 to 1920 px. Below 1080px grids start dropping columns; below 900px the period selector leaves the top bar; below 720px the sidebar is forced to its 72px rail, breadcrumbs and search are hidden, the canvas pads 16px and form grids become one column. These rules exist so a narrow window stays usable. They are incidental, not a supported phone layout, and so is the coarse-pointer rule that raises buttons and pills to 44px.

## Elevation & Depth

Hybrid, and deliberately recorded as it is built. The canvas is `canvas-lavender` under three fixed radial lavender gradients. Cards are translucent glass (white at 66%, `backdrop-filter: blur(14px) saturate(140%)`, a 1px near-white edge) with a soft violet-tinted ambient shadow. The sidebar (white at 50%, blur 18px) and top bar (white at 45%, blur 16px) are the same material, thinner. Shadows are always diffuse and violet-tinted; there are no hard or offset shadows.

### Shadow Vocabulary
- **Hairline lift** (`box-shadow: 0 1px 2px rgba(43, 15, 77, 0.06)`): the active nav item and the active option of a segmented control.
- **Ambient card** (`box-shadow: 0 10px 30px rgba(70, 30, 120, 0.08)`): every card at rest.
- **Raised** (`box-shadow: 0 30px 80px rgba(70, 30, 120, 0.18)`): drawers, modals, and interactive cards on hover.
- **Action glow** (`box-shadow: 0 8px 22px rgba(123, 53, 176, 0.32)`): under the primary button, the floating action and solid active pills.
- **Toast** (`box-shadow: 0 12px 32px rgba(16, 32, 48, 0.28)`): the toast only.
- **Focus ring** (`box-shadow: 0 0 0 3px #f1e9fa`): around a focused input, with a `signal-violet` border.

### Named Rules
**The Glass Over Canvas Rule.** Glass is the material of surfaces that sit on the lavender canvas: cards, sidebar and top bar at 66% and below, and the stronger 82% glass (`glass-strong`) of the sign-in card, the session-lock card and assistant message surfaces. Structure inside a card comes from flat tints (`neutral-tint`, `lavender-wash`, `surface-alt`) and hairlines.

**The Opaque Decision Rule.** The drawer and the modal are solid white over a dimmed, lightly blurred overlay (`rgba(26, 19, 38, 0.32)`, blur 2px). Where the user records a judgement, nothing shows through.

## Shapes

Soft, consistent rounding with three working radii: controls are gently rounded (10px: buttons, inputs, nav items, panels, toast, segmented track), cards are rounder (14px, also the dropzone), and chips, pills, the floating action and progress tracks are full pills. Small buttons and the inner options of a segmented control step down to 8px; the modal steps up to 18px. Avatars and dots are circles. Borders are 1px hairlines; the dropzone is the only dashed border (1.5px).

Icons are a single authored set of 24 by 24 stroke glyphs in a Lucide-like style (`shared/icon.component.ts`), drawn in `currentColor` with round caps and joins at a 1.8 stroke. They are sized 12 to 20px, 14px most often and 16px in navigation. A few small glyphs (the 13px status-badge icon, 12 to 14px check and cross marks in steppers and timelines) thicken to 2.2 to 2.6 so they hold at small size.

**The No Stripe Rule.** No coloured side stripe or top stripe on cards, rows or callouts. State is shown by a tint, a full 1px border in the state's border colour, or the tone of the text. The only accent lines in the system are the 2px underline of the active tab and the short 10px dash at the right of the active nav item.

## Components

Compact and restrained: controls are small, quiet at rest, and answer hover with the same lavender wash everywhere.

### Buttons
- **Shape:** gently rounded (10px), 34px tall, 14px side padding, 6px gap between icon and label, 13px medium text. Transitions run 0.18s.
- **Default:** white surface, violet-alpha border (`hairline-violet-mid`), `text` colour. Hover fills with `lavender-wash` and the border turns `orchid-mist`.
- **Primary:** the action gradient with white 600-weight text, no border, the action glow beneath. Hover brightens by 8% and lifts 1px. One per view.
- **Ghost:** transparent, `body` text, lavender wash on hover.
- **Danger:** white with `ko` text and a `ko-border` edge; hover fills `ko-bg` and the border turns `ko`.
- **Small / Icon:** small is 28px tall with 10px padding, 12px text and an 8px radius; icon-only is a 34px (or 28px) square with an `aria-label`.
- **Link button:** unstyled inline button in `ledger-violet`, underlined on hover.
- **Floating action:** a primary button as a 40px pill fixed 28px from the right and 24px from the bottom.
- **Disabled:** 50% opacity, `not-allowed` cursor, no hover response.
- **Focus:** 2px `signal-violet` outline, offset 2px.

### Chips
- **Style:** 22px pill, 8px side padding, 11px medium text, no border. Neutral chips are `body` on `neutral-tint`; a `.mono` chip switches to Plex Mono for identifiers.
- **State:** OK, KO, warn and info chips put the status foreground on its own tint; violet chips are `aubergine-violet` on `lavender-wash`; solid chips use the action gradient with white text for "new" counters. An outlined KO variant (1px `ko` border, 4px radius, mono) flags a hard failure code. A 6px dot in `currentColor` may lead the label.
- **Dashboard status pill:** the same 22px pill with a leading dot and an 11.5px label: late, in progress, to judge, blocked, done.

### Status Badge
Inline, borderless and unfilled: a 13px stroke icon (stroke 2.2) and a 12px medium label in one tone. Check-circle in green for succeeded / done / OK, a cross in red for failed / KO, a spinning refresh in `ledger-violet` for running (1.2s linear), a clock in amber for queued / pending.

### Pills, Segmented Controls and Tabs
- **Pills:** 30px full-pill filters, transparent at rest, lavender wash on hover; active gets a `signal-violet` border, `aubergine-violet` text and a lavender fill. The solid variant fills active with the action gradient.
- **Segmented:** a 10px-radius track (white at 70%, hairline border, 3px inner padding) holding 28px options at 12px; the active option is white with the hairline lift, or the action gradient in the violet variant.
- **Tabs:** 38px text tabs on a hairline baseline; active is `ledger-violet` with a 2px rounded underline inset 8px from each side.

### Cards / Containers
- **Corner Style:** 14px.
- **Background:** glass (white at 66%) with blur 14px and saturation 140%.
- **Shadow Strategy:** ambient card at rest; see Elevation & Depth.
- **Border:** 1px `glass-border`.
- **Internal Padding:** 20px; a flush card has none and clips its content (tables). A card head separates title and actions with 16px beneath.
- **Interactive:** lifts 2px on hover, takes the raised shadow and an `orchid-mist` border over 0.18s.
- **KPI tile:** a card with a 38px rounded-square icon (10px radius, tinted with the tone's `-bg`), a 22px metric and a 12px muted label. Analytics tiles count up over 800ms and are instant under reduced motion.

### Inputs / Fields
- **Style:** 38px tall, 12px side padding, 10px radius, 1px hairline border, white at 85%, 13px `ink` text. Textareas start at 84px. A field stacks a 12px 600-weight label 6px above its input.
- **Focus:** the border turns `signal-violet` with a 3px `lavender-wash` ring. Input-like wrappers (the top-bar search) show the same treatment on `:focus-within`.
- **Error:** border turns `ko-border` on a faint pink fill; a 12px `ko` message with an icon sits below.
- **Dropzone:** 1.5px dashed violet-alpha border, 14px radius, 24px padding; hover or drag-over fills with lavender wash and turns the border `signal-violet`.

### Tables
Full width, collapsed borders, 13px cells with 10px by 12px padding and hairline row dividers (none after the last row). Headers are 11px uppercase labels in `muted` on a faint `surface-alt` band, and every header cell carries `scope="col"`. Rows tint to `row-hover` on hover and `lavender-wash` when selected. Numeric columns are right-aligned with tabular figures. Wide tables scroll horizontally inside their wrapper.

### Navigation
- **Sidebar:** glass rail with the Hermes mark, brand name (Schibsted 700, 17px) and the mono tag. Groups are titled with a mono uppercase label; items are 36px tall, 10px radius, 13.5px medium in `body` with a `muted` 16px icon. Hover whitens the item (white at 75%); active is solid white with the hairline lift, `aubergine-violet` text, a `ledger-violet` icon and a 10px by 2px `signal-violet` dash at the right edge. Collapsed, it is an icon rail with titles as tooltips.
- **Top bar:** 58px glass strip with breadcrumbs on the left and tools on the right: a 32px search field (controls screens only), role switch, period selector, language switcher, assistant.
- **User block:** a rounded white-glass tile with a 32px gradient avatar, name, e-mail and a logout icon button that turns red on hover.

### Drawers and Modals
Both sit on the dimmed overlay and are opaque white with the raised shadow. The drawer is a right-hand panel `min(560px, 100vw)` wide that slides in over 0.28s; the modal is centred, `min(640px, 100vw - 32px)` wide with an 18px radius and fades in over 0.2s. Each has a head and a foot separated by hairlines (16px by 20px padding) around a scrolling body (20px padding, 16px gap); actions are right-aligned in the foot.

### Feedback
- **Error panel:** `ko` text on `ko-bg` with a full 1px `ko-border`, 10px radius, 12px by 16px padding. The warning panel is the same in amber.
- **Toast:** one at a time, bottom centre, `ink` background with white 13px text and an 8px dot (soft green for success, soft red for error). It rises 20px while fading in over 0.2s.
- **Empty state:** centred muted 13px text with 40px vertical padding.

### Verdict Band, Decision Options and Switch (halted fused run)
- **Verdict band:** the one dark surface of the product, on the page of a fused run stopped after its enrichment. Solid `midnight-plum` with a soft `iris-violet` light at its top-right corner, 18px radius, the raised shadow, white text and `lilac-haze` secondary text. It carries the phases of the run, one sentence in Schibsted 700 at a fluid 28 to 44px (the only place a heading goes above the display size), and a two-part bar of the enriched entries. On this surface the KO tone is `#ff9d8f` (8.2:1 on the plum) and the pending tone is `warn-border`; both are always paired with their label. It answers the question the page exists for; it is not a decoration, and no other screen uses it.
- **Decision options:** two opaque white cards (14px radius, ambient shadow), one way out each, with a drawn radio. The chosen one takes a `signal-violet` outline and shows its action; only one action is in view at a time, so the view keeps a single primary button.
- **Switch:** a native checkbox with `role="switch"`, drawn as a 38 by 22px pill. Off: `neutral-tint` with a `muted` 1.5px edge and a `muted` knob. On: `aubergine-violet` with a white knob. Locked on keeps its full colour; unavailable is faded to 45%. Used for the categorization steps, in a list beside the KO or on tiles when the steps are the whole decision.
- **Waiting pulse:** the node of the phase that waits for the user pulses slowly (1.8s). Like the spinner of a running status, it shows a state that lasts; it stops under `prefers-reduced-motion`.

### Charts
Hand-drawn inline SVG in `features/analytics/`: bars, a donut, a time series and a comparison chart, each backed by a data table. Series colours start from `aubergine-violet` and `iris-violet` and continue through a categorical palette that is local to the analytics feature and is not part of the token system.

### Named Rules
**The Visible Focus Rule.** Every focusable element shows focus: a 2px `signal-violet` outline offset 2px by default, or the `signal-violet` border with a 3px `lavender-wash` ring on inputs and input-like wrappers. Removing the outline is only allowed where the ring replaces it.

**The Announced Failure Rule.** A failed load or save shows an error panel with `role="alert"` that names the problem, and a Retry action whenever retrying can help. Toasts confirm success for 2.6s and hold errors for 6s; a success toast is `role="status"`, an error toast `role="alert"`.

**The Trapped Dialog Rule.** Every drawer and modal is `role="dialog"` (or `alertdialog` for destructive confirmation) with `aria-modal="true"`, traps focus with `cdkTrapFocus`, and closes on Escape.

**The Quiet Motion Rule.** Motion confirms a change of state and nothing else: 0.18s for hover and focus, 0.25s for layout shifts, a 0.35s fade-up of 8px when a page enters, all on `cubic-bezier(0.2, 0.7, 0.2, 1)`. Under `prefers-reduced-motion` every animation and transition collapses to instant.

## Do's and Don'ts

### Do:
- **Do** build screens from the global classes in `src/styles.scss` and the CSS-variable tokens; add component-local styles only for what those classes cannot express.
- **Do** keep one primary (gradient) button per view; every other action is a default, ghost, danger or link button.
- **Do** write every status in text next to its colour, using the status badge or a status chip.
- **Do** show state with a tint, a full 1px border, or text tone.
- **Do** keep text at 11px or above, and check any new text or tint colour for at least 4.5:1 contrast.
- **Do** use IBM Plex Mono for identifiers and technical names, and tabular figures with right alignment for numeric columns.
- **Do** give every table header cell `scope="col"`, every icon-only button an `aria-label`, and every drawer or modal `role="dialog"`, `aria-modal="true"`, a focus trap and Escape to close.
- **Do** report failures in an error panel with `role="alert"` and a Retry action, and confirm completed actions with a toast.
- **Do** use the 4px spacing scale and the three working radii: 10px for controls, 14px for cards, full pills for chips.
- **Do** design for laptop widths, about 1280 to 1920 px.

### Don't:
- **Don't** design phone-first or spend effort on phone layouts; the product is laptop only and the sub-900px rules are incidental.
- **Don't** introduce a real company name in code, copy, fixtures or documentation; the repository is anonymized and people in examples are fictional.
- **Don't** add a UI kit or a chart library; the interface is global CSS classes, a local icon component and hand-drawn inline SVG charts.
- **Don't** put a coloured side stripe or top stripe on a card, row or callout.
- **Don't** use green, red, amber or blue for anything that is not a state.
- **Don't** use either violet gradient as decoration or as a background behind content.
- **Don't** convey a status with colour alone.
- **Don't** set text below 11px.
- **Don't** make a drawer or modal translucent; both are opaque white over the dimmed overlay.
- **Don't** add hard or offset shadows; shadows here are diffuse and violet-tinted.
