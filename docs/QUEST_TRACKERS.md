# Character quest trackers

The Attunement and Legendary tabs inherit the existing Armory Quests visibility and roster access. The dashboard widget is per account, restricted to the active guild and current visible roster, with up to 20 selected healer-class characters. It never performs upstream requests during dashboard rendering; the Armory worker refreshes one selected candidate per tick within its existing budget. Resetting the dashboard layout clears the selection. No new DB table or migration.

Data comes from completed quest IDs; active quests are shown only on the character page. Incomplete/missing snapshots cannot establish non-completion. The Onyxia final quest proves the quest was completed, not current inventory ownership. BWL/Naxx placeholders intentionally have no speculative Classic quest IDs.

Taldramir is a partial, extendable catalog of verified quest IDs, not overall weapon completion. Crafting and item acquisition are not inferred from quest data. Parallel quest steps do not imply preceding quests. The five tracked IDs were verified from Wowhead quest pages linked by the walkthrough; other stages are intentionally excluded until confirmed. The Horde Onyxia catalog tracks 14 verified quest IDs; additional variant steps may need future verification.

Sources checked 2026-12-15:
- https://worldofwarcraft.blizzard.com/en-us/news/24303009/
- https://playermanual.com/games/world-of-warcraft/forever/dungeons-raids/raid-access/
- https://www.wowhead.com/forever/guide/raids/taldramir-the-whispering-wood-legendary-walkthrough
- https://www.wowhead.com/forever/quest=94859
- https://www.wowhead.com/forever/quest=94874
- https://www.wowhead.com/forever/quest=95013
- https://www.wowhead.com/forever/quest=95249
- https://www.wowhead.com/forever/quest=94915

Live QA: verify actual Blizzard completed quest coverage and IDs on both factions; inspect desktop/mobile themes; verify account isolation, visibility revocation and worker refresh on real profiles.


## Forever catalog re-verification — 2026-12-16

The main Taldramir chain now tracks seven verified quest IDs: 94859, 94862,
94874, 95073, 95013, 95249, 94915. The two additional quests are linked directly
from the preceding quest pages (Whispers of Power and The Cloud of Darkness).
The six Prove Your Work IDs (95256, 95257, 95258, 95310, 95311, 95323) are
reference links, not required personal quest flags; faction-specific variants
are not assumed. Alchemy quest IDs 95356 and 95035 are independently verified.
The six vessel item IDs, their current guide material lists, 25 Undying Leaves,
and later-stage item/spell IDs are displayed separately. Material quantities
are provisional guide requirements, not inventory counts. Crafting and loot
are not falsely marked complete. Original item/spell artwork is resolved
through the existing signed Blizzard Armory media endpoint and local cache.
Other classic legendary records (Thunderfury, Sulfuras, Atiesh, Ashbringer)
are not evidence of live acquisition in Forever; no such tracker is enabled
until the relevant content and quest chains are confirmed live.

Sources:
- https://www.wowhead.com/forever/guide/raids/taldramir-the-whispering-wood-legendary-walkthrough (updated 2026-12-13)
- https://www.wowhead.com/forever/quest=94862
- https://www.wowhead.com/forever/quest=95073
- https://www.wowhead.com/forever/quest=95356
- https://www.wowhead.com/forever/quest=95035
- https://www.wowhead.com/forever/quests/miscellaneous/legendary
- https://www.wowhead.com/forever/item=266153
- https://legacyofwarcraft.com/db/forever/quests/legendary.html

## Evidence review — 2026-12-16 (refs #216, #217)
The live Forever Wowhead record https://www.wowhead.com/forever/quest=95361/letter-of-recommendation-tailoring explicitly identifies quest 95361 and Shroud of Stars. Display as a separate crafter reference only. The December 13 walkthrough still has unknown completion quests for later stages; do not convert item/spell IDs to personal quest flags. The UI displays tracked-step counts instead of a potentially misleading overall legendary percentage. Malformed quest payloads remain unknown.

Onyxia faction IDs and the Alliance alternative 99435 were cross-checked against https://playermanual.com/games/world-of-warcraft/forever/dungeons-raids/raid-access/ (December 10). Blizzard's https://worldofwarcraft.blizzard.com/en-us/news/24303009/ lists Barrow Deeps, Hyjal Summit and Onyxia for December 9; https://worldofwarcraft.blizzard.com/en-us/news/24315281/wow-forever-hotfixes-december-15-2026 does not establish BWL/Naxx access or later Taldramir flags. No new raid/legendary unlock is inferred. Actual API completeness and permission acceptance remain open.

The Horde skull quest labels for 6582, 6583 and 6584 were incorrect in the
original tracker. Corrected to Scryer, Somnus and Chronalis respectively using
the direct live Forever quest records:
- https://www.wowhead.com/forever/quest=6582/the-test-of-skulls-scryer
- https://www.wowhead.com/forever/quest=6583/the-test-of-skulls-somnus
- https://www.wowhead.com/forever/quest=6584/the-test-of-skulls-chronalis
Quest completion IDs and terminal logic are unchanged.

## Horde introduction — 2026-12-17 (ref #217)

[Blizzard's live Forever raid guide](https://worldofwarcraft.blizzard.com/en-us/news/24320506/world-of-warcraft-forever-raids-now-live)
places Blood and Thunder before Warlord's Command. The [Forever quest record](https://www.wowhead.com/forever/quest=98325/blood-and-thunder)
and [Method's Forever guide](https://www.method.gg/wow-forever/onyxias-lair-attunement-in-wow-forever-how-to-get-the-drakefire-amulet)
identify it as quest `98325`. It is now the first of 15 tracked Horde steps.
The [Alliance variant `99435`](https://www.wowhead.com/forever/quest=99435/the-great-masquerade)
continues to count as the same step as `6403`. Neither an introductory flag
nor a variant flag demonstrates completion, inventory possession, or raid
access. Authenticated Blizzard profile evidence for both factions is still
required, and there is no verified basis to add BWL or Naxxramas requirements.

## Release gates

Both tracker features default to closed (`LEGENDARY_READY = False`, `ATTUNEMENT_READY = False`). The Legendary dashboard and its background refresh share the same gate; character tabs and direct routes are gated separately. Ordinary quest logs remain available under existing permissions. The isolated test fixtures may exercise enabled paths without authorizing release. Issues #216 and #217 remain open pending live evidence.
