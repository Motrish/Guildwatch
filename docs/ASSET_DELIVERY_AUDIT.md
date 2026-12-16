# Asset delivery audit — 2026-12-16

Scope: signed Armory item/spell images, name-based class/spec/profession/item images,
Legendary and recipe images, same-origin raster cache, Discord avatars and static
fingerprints. No database migration or CSP relaxation.

Findings: the Armory route returned a successful SVG fallback immediately on a
failed raster request, bypassing catalog and client fallback; metadata could also
contain a question-mark texture. It now tries bounded approved sources and cached
originals first. Existing item metadata and cached tooltips supply icon names.
Named textures use the existing Wowhead and Blizzard hosts. The exact Forever
staff texture (file ID 7957679) is allowed as a single fixed public URL, only as a
fallback; arbitrary paths on that host remain blocked. Three spell texture names
are taken from the actual Forever spell records. No invented weapon art.

Sources checked:
- https://wow-forever.gg/db/items/266153-taldramir-the-whispering-wood/
- https://wow-forever.gg/db/items/266151-twisted-bough-of-the-world-tree/
- https://wow-forever.gg/db/items/266152-bough-of-the-world-tree/
- https://assets.wow-forever.gg/icons/7957679.png
- https://foreverchanges.pro/item/266153/taldramir-the-whispering-wood
- https://www.wowhead.com/forever/spell=1279507/commune
- https://www.wowhead.com/forever/spell=1282595/enter-archimondes-fall
- https://www.wowhead.com/forever/spell=1296149/awaken-the-wisps

A Discord avatar path regex incorrectly required an extra literal backslash.
Fix retains profile existence check and private no-store response. All shipped
top-level CSS/JS/SVG assets now have content fingerprints. Missing artwork
remains visibly and programmatically distinguishable via the fallback response
header. CI verifies actual raster response bytes in the Legendary page, cache
reuse, failed primary CDN and exact URL allowlisting.

Limitations: CI uses synthetic raster fixtures, not a live Blizzard account.
No production credentials/host access in this review. A character render not
provided by Blizzard cannot be reconstructed as an authentic character image.
Not every new Forever item or spell has a publicly available original texture.
