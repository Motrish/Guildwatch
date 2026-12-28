# Inactive Forever capability catalogue – initial increment

Refs #281, #283. Version 2026-12-28.1. Twelve manually checked
Forever spell records across all nine classes, not an exhaustive catalogue.
Each record has a direct non-PTR Forever source URL and verified source
details only; no automated scraping or external planner dataset. The
English/German labels are identifiers, not copied tooltip text. "Verified"
here means the cited spell record, not a live spellbook observation.

Use the same-origin icon resolver in later UI integration. Null icons,
ranges/cooldowns and stacking groups mean unspecified, not zero or
compatible. The source pages list game-localized distance units; the
numeric ranges/radii are game units, not real-world measurements.

Particular differences are raid-wide [Windfury Totem](https://www.wowhead.com/forever/de/spell%3D8512/totem-des-windzorns),
[Battle Shout](https://www.wowhead.com/forever/de/spell%3D25289/schlachtruf)
and [Trueshot Aura](https://www.wowhead.com/forever/de/spell%3D19506/aura-des-volltreffers).
Do not extrapolate Classic group-only effects. Windfury air-totem exclusivity
is supported by the [Forever Shaman class guide](https://www.icy-veins.com/wow-forever/enhancement-shaman-melee-dps-pve-guide/).
Exact magnitude is intentionally omitted: Battle Shout source tooltip
and effect values differ. Pummel's stance requirement comes from the
[direct live spell record](https://www.wowhead.com/forever/spell%3D6552/pummel).
The German name is a localization only.

### Resolver and outstanding work

The resolver does not infer a player's talents, pet, stance, tool or learned
spell from class/spec alone. It only returns confirmed effects for the exact
catalogued spell ID supplied by the existing authorized server-side evidence
adapter plus the known class, level and required conditions. If a different
rank is learned, the current result is unknown (not a negative result).
No claimed spellbook endpoint or integration exists yet.

Before #283 can close: catalogue all relevant ranks and class/spec/talent
and effect scopes for buffs, debuffs, elemental totems, kicks, all dispel
types, healing and tank abilities; verify sources/patch changes, stacking
and exclusivity with live evidence where ambiguous; connect a permission-
checked, fresh capability resolver to the existing Armory/profile data or
explicitly flag gaps as unknown. Validate spec/talent conditions, target and
pet/form constraints, guests/unknown data, icon assets and stale signatures
in native PostgreSQL and browser tests. Keep `complete: false` until the
full coverage is reviewed. Do not equate catalogue presence with game
availability or guarantee that a player can cast a spell during an encounter.

No module, route, worker, Docker, export or Discord registration, network
call, activation, schema or CI change in this increment. Existing
activation restrictions remain unchanged. No issue closure.
