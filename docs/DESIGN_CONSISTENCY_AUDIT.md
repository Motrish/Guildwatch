# Guildwatch design consistency audit

Scope: main at 4cee1b96a9dbf2a631098a2575dd5591160131b8; 16 HTML templates, four CSS stylesheets, the theme preview script and the existing Chromium tests. Static review is separate from rendered acceptance.

| Area | Finding / change |
| --- | --- |
| Guild pages | Raid & Loot, monthly calendar, recipes: use the same compact heading as roster, dashboard and overview. |
| Settings | Admin, guild settings, roles, my characters and security audit use the shared page heading. Diagnostics, raid series, raid plan and wishlist align with that component and shared back actions. |
| Shared layout | One responsive width/gutter token for all main containers; remove competing width and heading overrides. |
| Forms | Shared textarea styles and focus treatment, radio/checkbox geometry separated from text inputs, checkbox-only labels aligned, bounded controls. |
| OAuth | Battle.net and Discord continuation pages inherit configured theme and fingerprinted CSS/JS; retain redirect and referrer behavior. |
| Themes | Browser theme-color follows selected palette and live preview. Unknown-class placeholders use palette tokens. Remove legacy dark backing behind already contrast-adjusted class colors. Item rarity text uses the same contrast algorithm as class text in all six palettes; original tooltip colors remain unchanged. |
| Tracker | Shared card radii and spacing, existing quest path and character tabs preserved; standard save action icon. |
| Intentional variations | Landing hero, narrow login/setup/invite/error pages, character header, game-style tooltips, talent trees, calendar, raid-board, Discord branding and WoW rarity/class colors. Do not homogenize functional game visuals. |

Browser acceptance expanded: existing responsive route visits capture screenshots at 390 and 1280px; installed-guild pages and all settings destinations covered at both widths; representative dashboard, roster, tracker and administration under all six persisted palettes; existing raid-plan, public landing, setup and Battle.net continuation checks capture additional screenshots. Assertions check viewport overflow, common main width, theme metadata and compact heading structure/size. Existing 320/390/768/1280/1536 character comparisons remain.

Limitations: CI fixtures are not a live site. Permission-specific states, one-time secret/key pages, Discord continuation, external API art and every combination of locale, theme, data and viewport still require dedicated visual verification. No permission, data or schema changes intended. All new tests and screenshot review pending at PR creation.

## CI follow-up: #931 and #934
Both runs passed PostgreSQL and security checks, then failed at the no-JavaScript Battle.net continuation audit: the document had committed but computed layout tokens were absent at measurement time. The audit now waits for document load and the real CSS tokens, then asserts finite values and the exact expected width/gutter. This does not bypass the layout checks or modify OAuth/CSP. A fresh CI run must confirm the fix and remaining setup/compose checks.
