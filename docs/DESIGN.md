# PBO design system

This page is the reference for anyone changing the web UI (`apps/web`, the
`.pbo-ui` layer). PBO has several **interface styles**, chosen in Settings ›
Appearance, in the user menu or with Ctrl K:

| Style | In a few words | References |
| --- | --- | --- |
| `console` | an administration tool: what needs attention, machines, disks, tasks (new installations) | `docs/design/mockups-v2/` |
| `bay` | the disks first, a piece of software | `docs/design/mockups-v1/baie-*`, `reglages-styles` |
| `matrix` | a table: which machine is on which disk, and since when | `matrice-*`, `reglages-styles` |
| `phrase` | one sentence and one colour say the state | `phrase-*`, `reglages-styles` |
| `classic` | the interface before version 1.0 (existing installations) | `docs/design/mockups/*.html` |

The page has three parts: what is common, one part per style, and how to add one.

## Common to all styles

### What a style is

- **Its tokens**: colours in light and dark, fonts, radii, in ONE css file under
  `.pbo-ui[data-style="<name>"]`. Tailwind maps them
  (`apps/web/tailwind.config.js`: `bg-surface`, `text-muted`, `bg-accent`…).
- **Its shell**: menu, toolbar, areas.
- **Its composition of three screens**: dashboard, resources, run in progress.
- **Optional, its own pages** (`pages`: a machine, the disks, a disk, a task) **and its
  own words** (`words`: some common texts said another way). Only `console` has them.

Everything else exists once: data (`useDashboard`, `useResources`,
`useDiskContents`, `RunMonitor`), models, menus, dialogs, routes, texts,
permissions. A style arranges shared parts; it never copies a page and never
decides what is allowed.

### Rules

- Never write a raw colour in a shared component: a token. Text on the accent is
  `text-accent-fg`, never `text-white`.
- Every text pair is WCAG AA (4.5:1), lines of controls and focus 3:1, in light
  and dark. `apps/web/tests/styles.test.ts`, `newStyles.test.ts` and `consoleStyle.test.ts`
  read the colours in the CSS of the styles.
- Everything works with the keyboard, the focus is visible, "reduce animations"
  is respected (`.pbo-ui` does it for every style).
- Show only what PBO knows. No estimated end time without a real basis.
- The colour of a disk is its identity, chosen by the operator. It is not a theme
  colour, and each style shows all of them.
- Fonts come from npm packages and are served by PBO (`console` uses the system font). Each has its licence in
  `apps/web/public/fonts`.
- Only the style in use is loaded: its code, its CSS and its font are one chunk.

### Hooks for a style

A shared page says what a part IS; the style decides how it looks:

| Hook | Meaning |
| --- | --- |
| `PageBar` (`src/shell/areas.tsx`) | title and actions of the page: in place, or in the toolbar of the shell |
| `DetailsPanel` | details of the selected item: beside the content, or in the panel of the shell |
| `.pbo-card` | a block of a page |
| `.pbo-dot` | the dot of a state |
| `data-tone` | the tone of a state (`ok`, `run`, `warn`, `err`, `off`) |
| `data-disk-color`, `data-disk-swatch` | the mark of a disk |
| `data-item`, `data-tone`, `data-disk-color` | an event of the calendar, its state, its disk |
| `data-kind-swatch` | the dot of a calendar filter (hidden where colours belong to the disks) |
| `UserMenu` `placement` | where the user menu opens (default `top-start`) |
| `machineActions` | what the dashboard needs for the menu of a machine |
| `data-scroll-area` | the element that scrolls, when it is not the window |

### The choice

`UI_STYLE` is stored like the other appearance settings. A new installation gets
`console`; an existing one keeps its style, and one older than this setting is stored as
`classic` (`settings_service.ensure_ui_style`). An unknown value means `console`.
`GET /setup/status` gives it before the login. `StyleProvider` shows nothing
before the style is loaded, so no other style flashes; `pbo:style` in the browser
only colours the loading screen.

The accent colours only exist in `classic` (`accents` in
`src/styles/registry.ts`). The setting is hidden elsewhere and its value kept. The
"side menu" setting is hidden the same way in a style without one (`sideMenu`).

## Style "console"

Files: `apps/web/src/styles/console`. Its rules (state of a machine, order of what needs
attention, next step, tree, height of the panel) are pure functions in `consoleModel.ts`,
tested in `tests/consoleStyle.test.ts`.

- **It answers in this order**: what is wrong, what to do next, which machines are backed
  up, where and when. The biggest thing on a screen is never a number.
- **Layout**: dark header (connection, "Back up now", "Restore…", search, inbox, account),
  tree on the left, page, panel of the tasks at the bottom. During a task, "Back up now"
  becomes "View the backup in progress" and the panel shows the live log. The folded
  groups, the height and the state of the panel are kept in the browser (`stored.ts`).
- **Tables and lines, no cards.** `DataTable` is the only table: on a phone each row
  becomes a line on two levels (`phone` on a column says where the cell goes).
- Corners of 3 px at most, no shadow, no gradient, no animation when something appears.
- **Icons** only say a state (`MarkIcon`) or name a disk (`DiskIcon`), never decorate a
  button or a menu entry. Each state has its own shape and a text for screen readers:
  tick in a circle, triangle, octagon, empty circle, play.
- **Colours**: one blue for what can be clicked; green, orange and red for states only.
  The colour of a disk is on its icon only, lighter when the disk is not plugged in.
- **A page, not a window**, for a machine (`/machines/:id`), a disk (`/disks/:id`) and a
  task (`/runs/:id`: backup, check, restore, eject). Opening a run goes to its page.
- **With PBS**, the backup in PBS and the copy on a disk are two columns and two dates.
- **Words**: `text.ts` for its own screens, `words.ts` for the common texts it says another
  way: machine, disk, backup, version, schedule, check, eject. One word per thing. A
  button says what it does. Never replace `planningV2.form.autoTitle`, `sentence` or
  `and` there: these names are saved on the server and recognised later.
- The system font, 13 px on a computer and 16 px on a phone.

| Token | Use | Light | Dark |
| --- | --- | --- | --- |
| `bg` | content | `#FFFFFF` | `#1B2023` |
| `subtle` / `--cs-tree` | table headers, tree | `#F4F5F6` | `#23292D` |
| `fg` / `muted` | text | `#222222` / `#55606A` | `#E4E7E9` / `#A9B3BB` |
| `accent` / `accent-text` | main button / links | `#1A66B3` / `#1A5FA8` | `#1A66B3` / `#7DB7EE` |
| `--cs-header` | header | `#22303C` | `#111619` |
| `--cs-selected` | current row of the tree | `#CFE2F5` | `#1F4468` |
| `--cs-ok` / `--cs-warn` / `--cs-err` | state icons | `#2E8540` / `#C47D00` / `#C9302C` | `#2E8540` / `#C47D00` / `#D9423B` |
| `--cs-run` / `--cs-wait` | in progress, waiting | `#1A66B3` / `#7D8891` | `#2F7FD0` / `#8B98A2` |

## Style "bay"

Files: `apps/web/src/styles/bay`. Its own words: `text.ts`. Its rules (height of a
disk, what is in the bay, columns): `bayModel.ts` and `views/resources/matrixModel.ts`, pure and tested.

- **Software, not a website**: areas separated by lines. On a computer the window
  never scrolls, each area does. The details panel can be closed and resized
  (mouse or arrow keys; the browser remembers it).
- **Lines rather than cards**, no icon in a tinted square, no decorative dot, no
  capitals with letter spacing. A state is a word; its colour and weight say more.
- **Neutral accent**: black on light, white on dark. The only strong colours are
  those of the disks. A warning is a line on the left with its text.
- **Font**: Archivo variable. Titles 25 px at 88 % width, body 14 px. The system's
  monospace for journals, serials, paths and commands.
- **A disk** is a block of its colour. The darker part is the room used. The height
  follows the capacity: 230 px for 1 TB, 35 px more each time it doubles, between
  200 and 330 px. A white band = a task writes on it. A sticker only for what is not
  ordinary (new, ejected, full, damaged, to verify).
- **Bay and shelf**: what is plugged in is in the bay, the running disk first, then
  those ready for a backup. The others are on the shelf.
- **Resources**: one row per machine, one column per disk. Beyond 4 disks the
  columns scroll and the name stays. On a phone, state and size move to the details.
- **Phone** (below 900 px): the page scrolls, the menu is a drawer, the details a
  full page, the task in progress takes the whole width.

| Token | Use | Light | Dark |
| --- | --- | --- | --- |
| `bg` | content | `#E3E8E9` | `#171D20` |
| `surface` | details panel, dialogs | `#F1F4F4` | `#1F272A` |
| `--bay-frame` | menu, status bar | `#C9D2D4` | `#0D1113` |
| `--bay-control` | buttons, fields | `#F8FAFA` | `#11171A` |
| `--bay-bay` | the bay | `#14191C` | `#07090A` |
| `border` / `border-strong` | lines / controls | `#B3BFC1` / `#728184` | `#364246` / `#68797E` |
| `fg` / `muted` | text | `#14191C` / `#4A5659` | `#EDF2F2` / `#A9B6B8` |
| `accent` | primary button, selection | `#14191C` | `#EDF2F2` |
| `success-text` | done | `#14603F` | `#7FD3AE` |
| `warning-text` | attention | `#6E4600` | `#F0C36A` |
| `danger-text` | failure | `#8A1F12` | `#F58F7C` |

| Disk | Free | Used | Text |
| --- | --- | --- | --- |
| none | `#C4CCCE` | `#A9B4B6` | dark |
| slate | `#5B6B73` | `#3E4A50` | white |
| blue | `#2C70C2` | `#174C8F` | white |
| green | `#1F7F58` | `#125A3C` | white |
| amber | `#F0B429` | `#D99A0B` | dark |
| red | `#C23B4A` | `#8A2230` | white |
| violet | `#7553C4` | `#4E3394` | white |

In the calendar the edge of an event is the colour of its disk. Its state is a sign
and a word; only a failure is red. The filters have no colour.

## Style "matrix"

Files: `apps/web/src/styles/matrix`. Words: `text.ts`. Rules (freshness, sentence,
timeline): `model.ts`, pure and tested.

- **The table is the screen**: one row per machine, one column per disk, on the
  dashboard and in Resources (filters, selection and actions there). It scrolls in
  its frame; the header and the names stay. Arrow keys go from cell to cell.
- **The colour of a cell is the age of the copy**, never the disk. PBO has one
  threshold, the reminder of the disks (`ROTATION_STALE_DAYS`): old from there,
  recent up to a quarter of it, in between otherwise. Dashes = no copy. The legend
  says the days. A damaged copy is written in the cell.
- **The disk** is a square of its colour above its column, with its state and how
  full it is.
- **The sentence** says what would be left if the server failed now, from the
  usable copies PBO knows. It says "has no copy", not "is lost": PBO does not know
  of copies made by something else.
- **Timeline**: backups of the last 35 days and the next rotations. A failure is an
  empty red mark, a rotation to come is dashed. Every mark is a button.
- **Task in progress**: one block per machine, that fills.
- Square corners, thin lines, no shadow. Hanken Grotesk; numbers and ids in the
  system's monospace.

| Token | Use | Light | Dark |
| --- | --- | --- | --- |
| `bg` / `surface` | content / menu, panels | `#F4F8F6` / `#E3EDE8` | `#0E1A1B` / `#152526` |
| `fg` / `muted` | text | `#10211F` / `#405852` | `#E6EFEC` / `#9DB3AF` |
| `accent` | primary button | `#0B5C49` | `#8FE3C0` |
| `--mx-nav-on` | current page | `#62D1A5` | `#8FE3C0` |
| `--mx-fresh` | recent copy | `#62D1A5` | `#8FE3C0` |
| `--mx-middle` | in between | `#B2DBCA` | `#2E6F5E` |
| `--mx-old` | old copy | `#E2C48E` | `#6A4C17` |

## Style "phrase"

Files: `apps/web/src/styles/phrase`. The sentence: `phraseModel.ts`, a pure and
tested function, data → tone, title, detail, two actions at most. Resources is the
shared page.

- **The first rule that applies wins**: a task in progress (blue); PBO cannot know,
  because Proxmox, PBS or the agent does not answer (neutral); the last backup
  failed, or a copy is damaged (red); nothing set up or no copy at all (neutral, with
  the next step); a machine without a copy, an old copy, a late disk or anything to
  do (yellow); all well (green).
- Never "all is safe" when PBO cannot know. "Read back without an error" only when
  every machine of the last backup was.
- A sentence is written whole in each language, never glued from words. One or two
  machines are named, more are counted; a name over 24 characters goes to the detail.
- **The flat colour** belongs to the dashboard, where a task in progress is also
  followed. The other pages are calm, with the same menu of words at the top.
- Schibsted Grotesk, large and tight. Its tabular figures spread the punctuation:
  the style does not use them.

| Token | Use | Light | Dark |
| --- | --- | --- | --- |
| `bg` | content | `#FFFFFF` | `#16141B` |
| `fg` / `muted` | text | `#1A1720` / `#5A5563` | `#F4F2F7` / `#B4AFBE` |
| `--ph-run` | task in progress | `#2B3FD6` | `#1E2C96` |
| `--ph-ok` | all well | `#3FC97E` | `#115232` |
| `--ph-warn` | attention | `#FFCB2E` | `#664C00` |
| `--ph-fail` | failure | `#C8271A` | `#7A1B12` |
| `--ph-idle` | not known, nothing yet | `#E6E3EB` | `#2B2735` |

Names: `unbroken()` (`phraseModel.ts`) keeps the name of a machine or a disk on one line
at its hyphen; a name of more than 22 letters may still be cut.

## Style "classic"

Sober and dense: neutral greys, one accent, little decoration. Its look does not
change. Files: `apps/web/src/styles/classic` (tokens and accents: `classic.css`). References: `docs/design/mockups/*.html` (open
`live-run-modal.html` in a browser; it has a light/dark switch).

### Colour

Neutral greys plus ONE steel-blue accent. Status colours are desaturated.
Each text pair below meets WCAG AA (≥ 4.5:1). Dots, rings and segments meet
≥ 3:1 against the surface.

| Token | Use | Light | Dark |
| --- | --- | --- | --- |
| `bg` | page background | `#F7F7F8` | `#0D0E10` |
| `surface` | cards, dialogs, menus | `#FFFFFF` | `#141518` |
| `subtle` | table header, inputs | `#F3F3F5` | `#1A1B1F` |
| `hover` | hovered/selected row, pressed chip | `#ECECEF` | `#212227` |
| `border` | hairlines, card borders | `#E4E4E8` | `#27282D` |
| `border-strong` | input borders, pressed chip | `#D2D3D8` | `#36383E` |
| `fg` | text | `#17181C` (17.7:1) | `#ECEDEF` (15.6:1) |
| `muted` | secondary text | `#585B63` (6.8:1) | `#A3A6AE` (7.5:1) |
| `faint` | labels, timestamps | `#6B6E77` (5.1:1) | `#878A93` (5.3:1) |
| `accent` | primary button, progress | `#2F5D8A` (white text 6.9:1) | `#3A6A9E` (white text 5.6:1) |
| `accent-text` | links, accent text | `#2B5782` (7.5:1) | `#8DB3DB` (8.4:1) |
| `focus` | focus ring | `#2F5D8A` | `#5C8CC2` (5.2:1) |
| `success` / `success-text` | done | `#3F8A5F` / `#2E6B48` (6.3:1) | `#5FA37A` / `#7DBB95` (8.2:1) |
| `warning` / `warning-text` | attention | `#B5862E` / `#87601A` (5.7:1) | `#C9A15A` / `#D2AE6A` (8.7:1) |
| `danger` / `danger-text` | failure, destructive | `#B4453F` (white 5.4:1) / `#A23D3A` (6.4:1) | `#B4504B` (white 5.0:1) / `#E38E8A` (7.4:1) |
| `console` / `console-fg` | run journal | `#F4F6F9` / `#2A2C32` (12.9:1) | `#0A0B0D` / `#D4D6DB` (13.5:1) |

The accent is reserved for four things:
- the primary button;
- the focus ring;
- progress (bars, rings, segments);
- links.

Never use it for decoration: no tinted backgrounds, tiles or chips. The
disk colours (`diskProfile.COLOR_CLASS`) are the disks' identity, chosen by
the operator; they are not theme colours.

#### Accents (Settings › Appearance, Phase 5j)

Steel blue is the default. Five predefined alternatives replace `accent`,
`accent-text` and `focus` (`classic.css`, `[data-accent]`). Every pair is AA:
white text on the accent ≥ 4.7:1, accent text ≥ 6.8:1, focus ≥ 5.7:1.

| Accent | Light accent / text | Dark accent / text / focus |
| --- | --- | --- |
| steel | `#2F5D8A` / `#2B5782` | `#3A6A9E` / `#8DB3DB` / `#5C8CC2` |
| teal | `#1F6B6B` / `#1C6363` | `#2A7A7A` / `#7CC4C2` / `#4FA3A1` |
| green | `#2F6B45` / `#2A6340` | `#3A7A52` / `#86C49B` / `#5AA676` |
| amber | `#8A5A12` / `#7D5210` | `#9A6A1E` / `#E0B36A` / `#C99A4A` |
| rose | `#A13A55` / `#963550` | `#A84862` / `#EB9AB0` / `#D27891` |
| violet | `#5E4A9E` / `#574394` | `#6B57AA` / `#B5A6EA` / `#9585D6` |

Other appearance settings, applied as attributes on the `.pbo-ui` root by
`ui/AppearanceProvider.tsx`:

- **Density** "compact" draws the page content at 90 %
  (`[data-shell-content]`); the shell keeps its size.
- **Collapsed menu** shows icons only, with each label as a tooltip.
- **Reduce animations**: "system" follows the OS, "yes" (`data-motion=reduce`)
  always, "no" (`data-motion=full`) never.

### Typography

- **Font**: Geist for everything. Figures are tabular everywhere
  (`font-variant-numeric: tabular-nums` on `.pbo-ui`).
- **Sizes**: body 14 px, secondary 13 px, labels 12 px. Page title 20 px
  (`PageTitle`); section title 14–15 px, semibold.
- **Monospace**: Geist Mono, ONLY for the run journal, serials, UPIDs,
  paths, commands and technical ids (`vm/100`, job ids, URLs). Never for
  sizes, percentages, durations or counts.

### Spacing and shape

- **Grid**: 4 px. Use paddings and gaps from 4, 8, 12, 16 and 20 px; 2 px
  half steps only inside controls.
- **Radius**: 6 px for controls and chips, 8 px for menus and inputs,
  12 px for cards and dialogs.
- **Fewer cards inside cards**: inside a card, separate lists and sections
  with hairlines (`border-t border-border`), not nested tinted boxes.

### States

- **« ● text »** (`ui/StatusDot.tsx`): a 7 px dot and the text, no pill.
  Used for disk states, protection, agent update states, SMART, and the
  "new disk" count in the sidebar.
- **Badges**: kept for exceptions only (a disk alert, "recommended"). A
  card's tags are plain text joined by " · ".
- **Status glyphs** (`ui/StatusIcon.tsx`): ONE component for everything
  that runs. It is used in the run modal (header, resources), the
  dashboard's last runs, Activity, disk history, toasts and the top-bar pill.

  | Kind | Glyph |
  | --- | --- |
  | `running` | ring that fills with `progress` (turns when unknown) |
  | `success` | full disc + thin check |
  | `failed` | full disc + cross |
  | `skipped` | dotted ring |
  | `pending` | empty ring |

### Icons

- **Style**: lucide icons at 16 px, stroke 1.5 (set globally on
  `svg.lucide`).
- **No tiles**: no icon inside a rounded square — not in titles, dialogs or
  the logo. The disk avatar is the exception: it is the disk's identity
  (colour or photo).

### Page titles and help

- **No "i" button** next to a title. The page's help is a tooltip on the
  title itself (`ui/PageTitle.tsx`, hover and keyboard focus).
- **Longer help**: use a "Learn more" link.

### Tables

- **Header**: normal case, `bg-subtle`, `text-muted`, 13 px, follows the
  theme.
- **Rows**: separated by hairlines.
- **Legacy CSS**: the legacy `styles.css` styles every `th`/`td`. `ui.css`
  neutralises that inside `.pbo-ui`, so a new table never inherits the old
  dark uppercase header.

### Logo

- **Mark**: two arcs (disks in rotation) around a spindle. Monochrome
  (`currentColor`), next to the word "PBO" (`ui/Logo.tsx`).
- **Files**: `docs/design/logo-mark.svg` and `docs/design/logo.svg`.
- **Favicon**: `apps/web/public/favicon/favicon.svg` follows the browser
  theme. The PNG/ICO versions and the manifest icons use the light mark on
  `#17181C`.

### Run modal

- **Header**: `StatusIcon`, the title, then ONE secondary line:
  type · time · disk (with its colour).
- **Progress**: the big percentage with a sans-serif stats line. Below it,
  ONE segmented bar (`StepBar`) with one segment per step:

  | Segment | Meaning |
  | --- | --- |
  | filled | done (green once the run succeeded) |
  | animated | in progress (the copy fills with its own %) |
  | hatched | skipped |
  | red | failed |

  Hovering a segment shows its name and duration (`runModel.stepTimings`).
  One line follows: « Étape 5 sur 7 · Nettoyage · rétention et GC · 42 s ».
- **Details**: the source → target route and the run id sit in a folded
  "Details" block.
- **Journal**: follows the theme (tinted panel in light mode). Level colours
  are the status tokens.
- **Focus**: the dialog takes the focus itself on open and when the run
  ends; the shared `ui/CloseButton.tsx` shows a ring on keyboard focus only.

## Add a style

1. Create `apps/web/src/styles/<name>/`:
   - `<name>.css`: the font (`@import` of its npm package) and the tokens under
     `.pbo-ui[data-style="<name>"]`, then the light theme with
     `[data-theme="light"]`. Every rule stays under this selector.
   - `index.ts`: exports `{ Shell, Dashboard, Resources }` (`StyleModule` in
     `styles/types.ts`) and imports the css. `pages` and `words` are optional.
   - `Preview.tsx`: the drawing shown in Settings, in HTML, with no import from the
     rest of the style.
2. Add the name to `UiStyle` and `UI_STYLES` (`styles/styleModel.ts`), its entry in
   `STYLES` (`styles/registry.ts`), and the same name to the choices of `UI_STYLE`
   in `settings_service.py` (a test compares both lists).
3. Add its name and one sentence, in English and French: `settingsV2.styles` in
   `src/i18n.ts`.
4. Put the licence of its font in `apps/web/public/fonts`.
5. Add its contrast checks to `tests/newStyles.test.ts` and its part to this page.
6. Look at every page in light and dark, at 1440, 1024 and 390 px: `npm run demo` shows
   them with fictitious data (<http://localhost:5174/demo>). The captures go
   to `apps/web/screenshots`, which git ignores.

No other style has to change. If a shared page lacks a hook, add the hook to the
page (table above): the other styles must stay as they are.
