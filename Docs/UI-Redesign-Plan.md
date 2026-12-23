# CuraMind UI redesign — design architecture and module plan

**Status:** approved · R1 done · R2 done · R3 (U08–U09 + copy/alignment pass) implemented 2026-12-23, awaiting owner review
**Mockups:** `Docs/design/landing-mockup.png` (`.html`), `Docs/design/app-mockup.png` (`.html`)
**Goal:** a premium, trustworthy clinical workspace — calm, editorial and precise — that feels like a tool a
cardiologist would choose, while keeping every guarantee already built (accessibility, privacy, traceability, CSP).

---

## 1. Design principles

1. **Evidence first.** The original passage, its source and why it ranks are always one click away; nothing decorative competes with them.
2. **Calm precision.** Quiet surfaces, generous whitespace, one accent colour, tabular numbers, no gimmicks (no ECG lines, fake vitals or invented percentages).
3. **Honest status.** Progress, method lanes and timings reflect real server state; "no match" is shown as normal, not as an error.
4. **Editorial reading.** Long passages are set in a serif at a comfortable measure, like a journal.
5. **Accessible by construction.** WCAG 2.2 AA everywhere, 44 px touch targets, visible focus, never colour alone.
6. **Fast and safe.** Self-hosted fonts and images, strict CSP unchanged, Lighthouse ≥ 95 performance / 100 accessibility.

## 2. Visual language

### 2.1 Colour (all text pairs verified ≥ 4.5:1)

| Token | Hex | Use | Key contrast |
|---|---|---|---|
| `navy-950` | `#0B1B2B` | Headings, primary text, app sidebar, dark bands | 17.4:1 on white |
| `navy-900` | `#10263B` | Dark cards, hover on navy | — |
| `navy-800` | `#173451` | Active nav item on navy | white 12.8:1 |
| `slate-700` | `#334155` | Body text | 10.4:1 on white |
| `muted` | `#5A6B7D` | Secondary text, metadata | 5.5:1 white · 5.1:1 porcelain |
| `teal-700` (**primary**) | `#0B625E` | Primary buttons, links, active states | white text 7.2:1 |
| `teal-600` | `#0E7A74` | Focus ring, meters, ticks | 5.2:1 on white |
| `teal-50 / 100 / 200` | `#EEF8F7 / #D3EFEC / #A8DED8` | Tints, chips, quote rules | teal-800 on teal-100 7.8:1 |
| `gold-300` | `#D9BE85` | Premium accent **on navy only** (kickers, icons, avatar) | 9.7:1 on navy · *never as text on white (3.2:1)* |
| `sapphire` | `#2B59C3` | Information, "expert consensus" label | 5.7:1 on info-50 |
| `porcelain` | `#F7F7F4` | Page canvas (warm, paper-like) | — |
| `white` / `subtle` / `border` / `border-strong` | `#FFF / #F1F3F5 / #E3E6EA / #CBD2D9` | Surfaces, hairlines | — |
| `success / warning / danger` | `#15803D / #A15C07 / #B42318` | Status, on their `-50` tints | 4.7 / 4.9 / 6.1:1 |

### 2.2 Typography

| Role | Font | Size / line height | Notes |
|---|---|---|---|
| Display (landing H1) | **Source Serif 4** 600 | 60/64, −0.022em | Italic teal for one emphasised word |
| H1 (app pages) | Source Serif 4 600 | 26–30/1.25 | Question headers, reader title |
| H2 | Source Serif 4 600 | 36–42/1.12 | Landing sections |
| H3 / UI headings | **Inter** 600–650 | 15–18 | Card titles, panels |
| Body | Inter 400 | 15–16/1.6 | Max 68 characters per line |
| Evidence passage | Source Serif 4 400 | 16.5/1.75 | Reader only |
| Meta / chips | Inter 500–600 | 11.5–13 | Tabular numbers for scores and timings |

Both fonts are open-source (SIL OFL), self-hosted as variable WOFF2 via `@fontsource-variable/*`, preloaded, `font-display: swap`. CSP `font-src 'self'` stays.

### 2.3 Space, shape, depth, motion

- 4 px base grid; section rhythm 96 px (landing), 24–28 px (app).
- Radius: 8 (inputs), 10 (buttons), 14 (cards), 20–28 (hero media, dialogs).
- Elevation: `shadow-sm` for cards, `shadow-md` for popovers, `shadow-lg` for hero media and floating cards; hairline borders everywhere.
- Motion: 150–220 ms ease-out; stage track steps (≥ 450 ms), fade-in for cards; everything disabled under `prefers-reduced-motion`.
- Icons: **Lucide** (stroke 2, 16–22 px), always paired with text or an accessible label.

### 2.4 Imagery

- Hero: **cut-out** of a smiling young female clinician (white coat, stethoscope) standing on the hero's bottom edge — **no frame, background, overlay cards or text on the image** (owner decision 2026-12-23). Source: Pexels #19596247 by Martins John (Pexels License: free commercial use; credit in footer). Background removed with rembg (`web/tools/cutout.py`); alternative cut-out kept: Pexels #4173248 (Gustavo Fring).
- Served as responsive AVIF/WebP (`640/960/1280` w), ≤ 120 KB at desktop size, explicit width/height (no layout shift), meaningful `alt`.
- Product imagery uses real UI (floating cards built from components), never fabricated statistics.

### 2.5 Voice

Plain, precise, clinical: "Ranked for relevance — not a recommendation." Avoid hype and diagnostic claims.

## 3. Information architecture

| Route | Audience | Purpose |
|---|---|---|
| `/` | public | **New landing page** (signed-in users see "Open workspace") |
| `/login`, `/signup`, `/forgot-password`, `/reset-password` | public | Split-screen auth with brand panel |
| `/privacy`, `/terms` | public | Research-use terms, data handling |
| `/app` | signed in | Search workspace (composer + case context drawer) |
| `/app/runs/:id` | signed in | Progress → results + reader (3-zone layout) |
| `/app/searches` | signed in | All recent searches (was "Saved searches" tab) |
| `/app/saved` | signed in | Saved searches |
| `/app/bookmarks` | signed in | Bookmarked passages |
| `/app/library` | signed in | *(optional, U10)* Browse the 30 publications |
| `/app/settings` | signed in | Account, data & retention, system status |

## 4. Screen specifications

**Landing (`/`)** — sticky translucent header (logo, Product · How it works · Evidence base · Privacy · For researchers, Sign in, Get started).
Hero split 55/45: eyebrow pill, serif headline, lead, two CTAs, 4 trust metrics; **right: clinician cut-out only** (transparent
PNG/WebP, no frame, no background, no cards or text over her), anchored to the hero's bottom border. Then: How it works (3 steps) → Evidence
you can trace (reader preview + 4 checks) → Privacy & responsible use (navy band, 4 cards, gold icons) → CTA band → footer with
disclaimer and photo credit. Mobile: image moves below the text, floating cards stack under it.

**Auth** — 50/50 split: form card left (Inter, 400 px), right a navy brand panel with the portrait (cropped) and a short
"Every passage cited" proof. Mobile: form only.

**App shell** — navy sidebar 248 px (logo, New search, Searches, Saved, Bookmarks, Library, Recent list, account footer),
collapsible to 72 px icons; top bar with breadcrumbs, quick-ask field (Ctrl K), system status dot. Mobile: drawer.

**Workspace** — centred composer card (large serif placeholder question), example prompts as chips, "Case context" opens a
right-hand drawer with the seven groups (not inline), live BMI, filled-group chips under the composer, synthetic confirmation,
primary "Search evidence".

**Run page** — question header (serif) with context chips, actions (Save, Export, New search) and the real stage timeline.
While running: stage track + three method lanes + skeletons. Results: list (left) with sort (Relevance · Newest · Guidelines
first), cards with rank, type, section, whole-sentence excerpt, method chips, relevance meter; reader (right) in serif with
highlighted query terms, Open source / DOI / Bookmark, "Why this ranks" table with meters and weights, disclaimer.

**Saved / Searches / Bookmarks** — table-style lists with filters, expiry badges, row actions, confirmation dialogs.

**States** — illustrated empty states (line icons, no stock art), skeletons that match final layout, error panels with reference codes.

## 5. Quality budgets

| Area | Budget |
|---|---|
| Accessibility | axe 0 violations (all screens), Lighthouse a11y 100, keyboard-only walkthrough |
| Performance | Lighthouse performance ≥ 95 on `/` and `/login`; landing JS ≤ 120 KB gzip; LCP ≤ 2.5 s (slow 4G); CLS ≤ 0.05 |
| Security | CSP unchanged (self-hosted fonts/images, no inline scripts); 0 CSP violations in walkthrough |
| Visual regression | Screenshot baselines per screen at 1440 / 1024 / 390 px |

## 6. Technical approach

- Tailwind v4 `@theme` tokens replace the current palette (one source of truth; design page shows live contrast).
- `lucide-react` icons; `@fontsource-variable/inter` and `@fontsource-variable/source-serif-4`.
- Components rebuilt in `web/src/components/ui/` (Button, IconButton, Input, Select, Textarea, Checkbox, Switch, Badge/Chip,
  Card, Tabs/SegmentedControl, Dialog, Drawer, Popover/Menu, Tooltip, Toast, Skeleton, Meter, EmptyState, PageHeader).
- Marketing pages in `web/src/marketing/` (lazy-loaded separately from the app bundle).
- Image pipeline: a script converts the hero JPG to AVIF/WebP sizes at build time (Pillow), committed under `web/src/assets/`.
- No backend changes required except an optional `/api/v1/library` for U10 and query terms for highlighting (already in `query_payload`).

## 7. Module plan (U01–U12)

| # | Module | Scope | Acceptance | Depends |
|---|---|---|---|---|
| U01 | Design tokens & fonts | New colour/type/space/radius/shadow tokens; self-hosted Inter + Source Serif 4; base styles | Design page contrast table all AA; fonts load with CSP; no layout shift | — |
| U02 | Component library v2 | Rebuild primitives above with Lucide icons, focus styles, sizes, states | Design page shows every component/state; axe 0; keyboard operable | U01 |
| U03 | Image pipeline | Hero AVIF/WebP srcset, credits, loader component | Hero ≤ 120 KB, no CLS, alt text | U01 |
| U04 | Landing page | Header, hero with clinician image + floating cards, How it works, Traceability, Privacy band, CTA, footer; responsive | Matches mockup at 1440/1024/390; Lighthouse ≥ 95/100; links work | U02, U03 |
| U05 | Public pages | Privacy, Terms of research use, 404 in the new style | Content reviewed; linked from footer | U04 |
| U06 | Auth redesign | Split-screen login/signup/forgot/reset with brand panel; password visibility toggle | All auth flows + tests pass; no blank states | U02, U03 |
| U07 | App shell v2 | Navy sidebar (collapsible), recent searches, top bar with quick-ask (Ctrl K), account menu, mobile drawer | Desktop/tablet/mobile layouts; focus management; skip link | U02 |
| U08 | Search workspace v2 | Composer, prompt chips, case-context drawer, context chips, validation | Submits to `/runs`; context unchanged semantics; BMI preview | U07 |
| U09 | Run page v2 | Question header, stage timeline, lanes, sorted results list, serif reader with query-term highlighting, "Why this ranks" meters | Order/scores match API; stages accurate; reader keyboard flow | U07 |
| U10 | Library & history v2 | Searches / Saved / Bookmarks as filterable tables; optional evidence library (30 publications) | Two-user isolation unchanged; confirmations; export | U07 |
| U11 | States, motion & polish | Empty/error/offline/expired states, skeletons, toasts, reduced motion, micro-interactions | Every state has message + action; reduced-motion verified | U08–U10 |
| U12 | Quality gate | Update e2e walkthrough, visual baselines (3 widths), axe, Lighthouse, CSP check, docs | All budgets in §5 met; 0 regressions in 137 backend / 24 frontend tests | U04–U11 |

**Suggested milestones**
- **R1 Brand & landing** (U01–U05): new look visible on `/` — the first thing users see.
- **R2 Auth & shell** (U06–U07): every screen inside the new frame.
- **R3 Core workflow** (U08–U09): workspace and results/reader redesigned.
- **R4 Complete** (U10–U12): history, polish and the quality gate.


### 7.1 R1 status (2026-12-23)

| Module | State | Evidence |
|---|---|---|
| U01 Tokens & fonts | ✅ | `web/src/index.css` new palette/type tokens; Inter + Source Serif 4 self-hosted, Latin subsets preloaded; all 18 token pairs ≥ 4.5:1 (Design page) |
| U02 Components | 🟡 partial | `Logo`/`LogoMark`, Lucide icons, marketing buttons; app primitives (Button, Fields…) restyle moves to R2 with U06/U07 |
| U03 Images | ✅ | Clinician cut-out (owner choice) as WebP 480/720/960 (41/80/125 KB) with srcset; credit in footer; CLS 0 |
| U04 Landing | ✅ | `/` = `web/src/marketing/LandingPage.tsx` + `MarketingLayout.tsx`; signed-in users see "Open workspace" |
| U05 Public pages | ✅ | `/privacy`, `/terms`, 404 in `web/src/marketing/PublicPages.tsx`; linked from header/footer |

Checks: `npm run ci` (build + 27 vitest), backend `unittest` 165 run / 137 pass / 28 live skipped, `web/e2e/public-check.mjs` 23/23
(axe WCAG 2.2 AA on 4 pages × 2 widths, hero load, anchors, keyboard drawer, no console/CSP issues), signed-in `web/e2e/ui-check.mjs` 32/32.
Lighthouse `/`: desktop 100 / 100 / 100 (perf / a11y / best practices); mobile (simulated slow 4G, 4× CPU) perf 89–91, a11y 100, CLS 0, TBT ≤ 70 ms.
Mobile perf < 95 is client-side rendering cost (LCP ≈ 3.1 s); closing it needs build-time prerendering of the landing HTML — proposed for U12.
SEO score is intentionally low: pilot keeps `noindex` + robots disallow.
Performance changes made: auth pages and workspace shell lazy-loaded (form libraries no longer on `/`), idle prefetch of auth/workspace chunks,
transform-only hero entrance, zod `jitless` (`web/src/lib/zod.ts`) so the strict CSP logs no eval probe.


### 7.2 R2 status (2026-12-23)

| Module | State | Evidence |
|---|---|---|
| Landing tweaks | ✅ | Hero fills the first screen (`min-h: 100svh − 72px` header); portrait scales with screen height; minimal editorial evidence card; new portrait (Antoni Shkraba / Pexels #6749773) |
| U02 (rest) | ✅ | `Field` (48 px, teal focus ring, password show/hide), `SubmitButton`, `Notice`, `Button`, `Fields` restyled; global focus outline moved into `@layer base` so ring-based focus styles apply |
| U06 Auth | ✅ | Split-screen `AuthShell`: form column + navy brand panel (proof points, dark-variant portrait `clinician-dark-*.webp` without light fringe); mobile = form only; Terms/Privacy links |
| U07 App shell | ✅ | Navy sidebar 248 px ↔ 72 px icons (remembered), New search CTA, Lucide nav, Recent searches (last 5 runs), breadcrumbs, Quick ask (Ctrl K) → composer, status link, account menu, mobile drawer |

Checks: `npm run ci` 27 vitest; `web/e2e/public-check.mjs` 32/32 (adds hero-height at 3 viewports, login/signup axe at 1440/390, brand panel visibility,
password toggle); signed-in `web/e2e/ui-check.mjs` 36/36 (adds quick ask, sidebar collapse, axe on both); backend unittest OK (28 live skipped).
Next: R3 — U08 workspace composer + context drawer, U09 run page/results/reader.


### 7.3 R3 status (2026-12-23)

| Item | State | Evidence |
|---|---|---|
| Sidebar toggle | ✅ | Collapse/expand button next to the logo (PanelLeftClose/Open), remembered per browser |
| Alignment | ✅ | App content shares the breadcrumb's left edge (no centred max-width box); duplicate app footer removed |
| Copy pass | ✅ | Landing, auth, app pages, notices and dialogs shortened to one line each |
| U08 Workspace | ✅ | Centred composer card (serif input, Case context + Search inside), short example chips, case context as a right-hand panel on desktop (inline on mobile), redundant field labels hidden visually |
| U09 Run page | ✅ | Serif question header, icon Save / CSV / JSON, compact meta row with stage timings, rank numerals + relevance meters on cards, serif reader with meter bars in "Why ranked" |
| Lists | ✅ | Saved searches as one list with icon actions; shorter empty states |
| Bug fixes | ✅ | Excerpts no longer drop the passage start when a full stop is glued to a reference number; quick-ask question no longer re-applied later; reader no longer hidden under a sticky header |

Checks: 30 vitest, `web/e2e/public-check.mjs` 32/32, signed-in `web/e2e/ui-check.mjs` 36/36.
Next: R4 — U10 library (optional), U11 states/empty illustrations, U12 quality gate (visual baselines, Lighthouse, landing prerender for mobile perf).

## 8. Decisions for the owner

1. Approve the palette (navy + clinical teal, gold accent on navy only) and fonts (Source Serif 4 + Inter).
2. ✅ Hero: clinician cut-out only (Pexels #19596247) — confirm, or choose the alternative (#4173248).
3. Landing headline: "Clinical evidence, *ranked* and cited in seconds." (or provide preferred wording).
4. Include the optional **Evidence library** page (U10)?
5. Dark mode: not proposed for v1 (clinical reading in light mode); add later if wanted.
