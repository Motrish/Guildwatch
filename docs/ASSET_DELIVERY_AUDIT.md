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

## External HTTP audit — 2026-12-16
Read-only GitHub Actions job 153591639635, run 49845889286, audit branch
`audit/live-wow-assets-20261216`; production source commit 34a9e14.
249 requests: Wowhead 121/121 JPEG (93 named textures, 27 talent backgrounds,
1 questionmark control); Blizzard /forever/icons/56 0/93 (HTTP 403 on this
runner); Forever fixed PNG 2/2; Discord role PNG 4/4; Umbral Market 28/28
JSON (including the 32,474-row auction item catalog, 26 tooltip calls and
recipe catalog); quest catalog JSON 1/1. All 93 named images decoded and
none matched the exact RGB questionmark control. This is a reachability and
raster test, not a byte-for-byte comparison against the live game client.
38 of 39 tracker items had a publicly available raster; Hexxed Cloth
(266143) had malformed icon metadata. Verified its actual linked PNG
https://assets.wow-forever.gg/icons/5931420.png via
https://wow-forever.gg/db/items/266143-hexxed-cloth/.
Commune (1279507) has the exact linked PNG
https://assets.wow-forever.gg/icons/1408837.png from
https://wow-forever.gg/db/spells/1279507-commune/.
The two new fixed URLs are explicit, not a domain-wide allowlist. The
audited 35 valid tracker item names now provide cold-cache fallback even
when quest items are absent from the auction catalog. Regression checks
all 42 distinct signed tracker item/spell routes with no Blizzard media
or cached catalog data. No production host access, authenticated
Blizzard credentials, or live character/account image verification.

## Follow-up evidence review — 2026-12-16
Audit #3 (run 49880004045, head dd2fe05) was downloaded and parsed: 123
raster responses and 93 HTTP 403 responses; 40 metadata responses (catalog
plus 39 tracker items). All 35 nonempty tooltip icon names match the exact
curated item mapping; four blank names require fixed references. Only the
questionmark control matched its decoded pixel hash. This does not establish
byte-for-byte or semantic identity against the game client. Incendius' Fury
266139 was independently cross-checked against the item page's linked
https://assets.wow-forever.gg/icons/132093.png and Wowhead's named texture
ability_creature_cursed_01.jpg; the images show the same artwork. Hexxed
Cloth and Commune fixed references were also visually checked via their
linked public item/spell pages. The public report now covers the exact 42
tracker media references, reports metadata drift, rejects a questionmark
match as availability evidence, probes the public recipe and quest catalogs,
Discord role icons at both configured sizes, and samples regional Blizzard
icon paths. The report remains non-gating for provider availability and
never claims semantic identity. Authenticated Blizzard and live application
QA remain separate. Both rank activation locks are outside this change.
