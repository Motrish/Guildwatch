# Asset delivery audit — 2026-12-16

Scope: signed Armory item/spell images, name-based class/spec/profession/item images,
Legendary and recipe images, same-origin raster cache, Discord avatars and static
fingerprints. No database migration or CSP relaxation.

Findings: the Armory route returned a successful SVG fallback immediately on a
failed raster request, bypassing catalog and client fallback; metadata could also
contain a question-mark texture. It now tries bounded approved sources and cached
originals first. Existing item metadata and cached tooltips supply icon names.
Named textures use the existing Wowhead and Blizzard hosts. The exact Forever
staff texture (file ID 7957679) and Nordrassil's Hope (4279015) are allowed as two fixed public URLs, only as
fallbacks; arbitrary paths on that host remain blocked. Signed named-texture URLs also use the existing alternate-CDN logic; expired cache entries still refresh. Three spell texture names
are taken from the actual Forever spell records. No invented weapon art.

Sources checked:
- https://wow-forever.gg/db/items/266153-taldramir-the-whispering-wood/
- https://wow-forever.gg/db/items/266151-twisted-bough-of-the-world-tree/
- https://wow-forever.gg/db/items/266152-bough-of-the-world-tree/
- https://assets.wow-forever.gg/icons/7957679.png
- https://wow-forever.gg/db/items/271789-nordrassil-s-hope/
- https://assets.wow-forever.gg/icons/4279015.png
- https://foreverchanges.pro/item/266153/taldramir-the-whispering-wood
- https://www.wowhead.com/forever/spell=1279507/commune
- https://www.wowhead.com/forever/spell=1282595/enter-archimondes-fall
- https://www.wowhead.com/forever/spell=1296149/awaken-the-wisps

A Discord avatar path regex incorrectly required an extra literal backslash.
Fix retains profile existence check and private no-store response. All shipped
top-level CSS/JS/SVG assets now have content fingerprints. Missing artwork
remains visibly and programmatically distinguishable via the fallback response
header. Catalog refresh preserves a previously known icon when an upstream snapshot supplies a generic question mark; tooltip hydration no longer replaces an original with explicit question-mark metadata. CI verifies all declared class/spec/profession/tracker name routes using cached rasters, static fingerprints, actual raster response bytes in the Legendary page, cache
reuse, failed primary CDN and exact URL allowlisting.

Limitations: CI uses synthetic raster fixtures, not a live Blizzard account.
No production credentials/host access in this review. A character render not
provided by Blizzard cannot be reconstructed as an authentic character image.
Not every new Forever item or spell has a publicly available original texture.

## CI #1011 visual follow-up
All five CI jobs passed on fe519e4. Review of the 203 screenshots exposed a pre-existing full-size question-mark background on the talent trees when upstream artwork is absent. Full-size backgrounds now fail with 404 rather than returning an icon SVG, allowing the existing neutral background/overlay to remain visible. Browser fixtures now cover all declared named textures and talent backgrounds, with raster-response assertions for the talent tree. These deterministic test images are not original game artwork; live-provider acceptance is still separate. New CI and screenshots required before merge.

## Public source probe (refs #215, #45)
Run from checkout with installed application dependencies:
`python scripts/audit-wow-assets.py > wow-asset-audit.json`.
The separate WoW public asset audit workflow collects a report without making
third-party availability a merge requirement or changing the existing Server CI.
It probes the declared named icons on both approved CDNs, talent backgrounds,
fixed Forever artwork, the public catalog, tracker item tooltips and derived
named textures. Reports record UTC, URL, HTTP status, content type, decoded
dimensions and SHA-256; a raster response is not proof of correct artwork.
Compare visual identity against the referenced item/spell metadata, and test
authenticated character media, recipe data and Discord profiles separately on a
controlled instance. No credentials or private character identifiers are used.
The local review environment could not resolve the public hosts; this is not
evidence of upstream downtime. Keep #215 open until real-provider and application
delivery evidence is complete. No security allowlist expansion.
