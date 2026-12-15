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
