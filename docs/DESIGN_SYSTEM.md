# Guildwatch interface design system

The shared tokens in `static/portal.css` apply to all palettes, including OAuth continuation pages. Feature CSS uses the same tokens rather than separate palettes.

| Area | Standard |
| --- | --- |
| Page layout | Shared fluid container: maximum 1920 CSS px, 20 px side gutters on desktop, 12 px at or below 700 px. Preserve intentional local form and text widths. |
| Spacing | 4 / 8 / 12 / 16 / 20 / 24 px |
| Typography | Body 15 px, controls/tables 13 px, headings 32 / 22 / 18 px; smaller mobile headings |
| Controls | 42 px desktop, 44 px mobile, 34 px compact desktop controls |
| Radii | 6 px small, 8 px controls, 12 px cards, 16 px hero |
| Cards | 20 px desktop, 14 px mobile, 12 px narrow mobile padding |
| Tables | Shared header, separators, hover and contained overflow; mobile member cards retain their semantic table markup |
| Colors | Use existing theme variables for surfaces, text, borders, roles and status; don't hard-code dark backgrounds |

Preserve class and item-quality colors, Warcraft artwork, talent coordinates, branded Discord controls and game tooltip palettes. Compact specialization editing and drag/drop raid groups remain feature-specific. No new external assets or dependencies.

Regression coverage: `tests/browser_mobile.py` checks computed component styles, responsive widths (including 1920 and an above-cap 2560 px viewport) and theme preview in addition to existing functional tests.

## Information density

Use a compact application page heading, not a marketing hero, for authenticated workflow pages. Keep date/time, guild/realm and counters in one primary location. Use the main navigation instead of repeating shortcuts; preserve context-specific actions and multi-guild management access. Keep security notices, consent, data freshness and missing-data states explicit. Optional explanatory text may use native `details` with a descriptive summary. Maintain native form and no-JavaScript behavior. Do not remove information solely to make a page look smaller.

## Wide desktop layout

The shared page cap remains 1920 CSS px. `static/wide-layout.css` is loaded after feature styles: personal widgets use one column through 700px, two above 700px, and three from 1440px. Calendar and legendary widgets can span two columns at wide sizes; DOM and keyboard order remain the saved order (no dense packing). Paired working areas start at 1024px; large raid cards retain full width, compact cards can share a row at 1440px. Talent builds compare side by side from 1720px, with their original node geometry. Preserve mobile layouts, narrow authentication/secret pages and intentional local control widths. The browser audit covers every installed fixture route at 1920px and representative routes above the cap at 2560px; live role/data combinations still need owner acceptance.

Rank policy fields keep their native disabled fieldsets and activation lock; the new table uses a contained card layout on small screens. Functional Chromium checks also exercise dashboard changes and persisted raid plans at 1920px, plus an existing event editor and the public landing page.

Visual follow-up: the single-event administration table explicitly spans the full settings grid (the compact single-panel rule must not cap it). Browser regressions verify the panel geometry and the new stylesheet content fingerprint. Original WoW asset delivery is coordinated separately in PR #213; raster fixtures are not a live upstream-artwork verification.

Imported calendar rosters with more than eight participants retain their full-width event cards. Within each visible status group (or the alphabetic list when statuses are hidden), participants use one column through 700px, two from 701px, three from 1024px and four from 1440px. Compact cards retain one column. Grid placement follows source and keyboard order; character links, status visibility, class colors and tooltips are unchanged. The Chromium fixture checks 40 participants across breakpoint boundaries and captures the opened roster at mobile, tablet, desktop and Full HD sizes.
