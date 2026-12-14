# Guildwatch interface design system

The shared tokens in `static/portal.css` apply to all palettes, including OAuth continuation pages. Feature CSS uses the same tokens rather than separate palettes.

| Area | Standard |
| --- | --- |
| Spacing | 4 / 8 / 12 / 16 / 20 / 24 px |
| Typography | Body 15 px, controls/tables 13 px, headings 32 / 22 / 18 px; smaller mobile headings |
| Controls | 42 px desktop, 44 px mobile, 34 px compact desktop controls |
| Radii | 6 px small, 8 px controls, 12 px cards, 16 px hero |
| Cards | 20 px desktop, 14 px mobile, 12 px narrow mobile padding |
| Tables | Shared header, separators, hover and contained overflow; mobile member cards retain their semantic table markup |
| Colors | Use existing theme variables for surfaces, text, borders, roles and status; don't hard-code dark backgrounds |

Preserve class and item-quality colors, Warcraft artwork, talent coordinates, branded Discord controls and game tooltip palettes. Compact specialization editing and drag/drop raid groups remain feature-specific. No new external assets or dependencies.

Regression coverage: `tests/browser_mobile.py` checks computed component styles, responsive widths and theme preview in addition to existing functional tests.
