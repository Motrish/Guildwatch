from database import execute_portable, execute_many, begin_raid_write, named_rows, raid_write_lock, table_exists, json_array_select, database_errors
from blizzard_config import configured_for, settings_for
"""Refresh the configured single-guild Armory cache even without page visits."""
import sqlite3
import os
import time

from armory import equipment
from armory_v2 import identity, section_data
from battlenet import refresh_roster, roster_snapshot
from blizzard_config import configured

INTERVAL = 60
BATCH_SIZE = 6
PROFESSIONS_TTL = 24 * 3600


def refresh_once(connect):
    if not configured_for(connect):
        return

    now = int(time.time())
    with connect() as db:
        named_rows(db)
        guild = execute_portable(db,"""
            SELECT g.* FROM portal_config c JOIN guilds g ON g.id=c.value
            JOIN bnet_rosters b ON b.guild_id=g.id
            WHERE c.name='site_guild' AND g.approved=1 AND b.enabled=1
        """).fetchone()
        if not guild:
            return

        # Gunicorn workers share the same database. Only one can reserve a tick.
        reserved = execute_portable(db,"""
            INSERT INTO portal_config VALUES ('armory_refresh_tick', ?)
            ON CONFLICT(name) DO UPDATE SET value=excluded.value
            WHERE CAST(portal_config.value AS INTEGER)<=?
        """, (now, now - INTERVAL)).rowcount
        if not reserved:
            return

    status = refresh_roster(connect, guild)
    if status in ("disabled", "changed", "unsupported", "unconfigured"):
        return

    gid, realm = guild["id"], guild["realm"]
    with connect() as db:
        snapshot = roster_snapshot(db, gid)
        if not snapshot:
            return
        cache = {(region, slug): (fetched or 0, attempted or 0) for region, slug, fetched, attempted in execute_portable(db,"""
            SELECT a.region,a.slug,p.fetched,a.attempted
            FROM armory_section_attempt a LEFT JOIN armory_sections p
            USING(region,slug,section) WHERE a.section='professions'
            UNION ALL
            SELECT p.region,p.slug,p.fetched,0 FROM armory_sections p WHERE p.section='professions'
            AND NOT EXISTS (SELECT 1 FROM armory_section_attempt a
                            WHERE a.region=p.region AND a.slug=p.slug AND a.section=p.section)
        """)}
        gear = {(region,slug):(fetched or 0,attempted or 0) for region,slug,fetched,attempted in execute_portable(db,"""
            SELECT a.region,a.slug,p.fetched,a.attempted FROM armory_attempt a
            LEFT JOIN armory_cache p USING(region,slug)
            UNION ALL
            SELECT p.region,p.slug,p.fetched,0 FROM armory_cache p
            WHERE NOT EXISTS (SELECT 1 FROM armory_attempt a WHERE a.region=p.region AND a.slug=p.slug)
        """)}
        loot_enabled = not execute_portable(db,"SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='loot'",(gid,)).fetchone()
    candidates = []
    gear_candidates = []
    for character in snapshot["characters"]:
        key = identity(realm, character["name"])
        if not key:
            continue
        fetched, attempted = cache.get(key, (0, 0))
        if now - fetched >= PROFESSIONS_TTL and now - attempted >= 900:
            candidates.append((attempted, fetched, character["name"]))
        fetched, attempted = gear.get(key,(0,0))
        if loot_enabled and now-fetched > 21600 and now-attempted >= 900:
            gear_candidates.append((attempted,fetched,character["name"],character.get("classToken","")))
    jobs = []
    professions = sorted(candidates)[:BATCH_SIZE]
    equipment_profiles = sorted(gear_candidates)[:2]
    for index in range(max(len(professions),len(equipment_profiles))):
        if index < len(professions):
            jobs.append((professions[index][2],None))
        if index < len(equipment_profiles):
            jobs.append(equipment_profiles[index][2:])
    for name, character_class in jobs:
        with connect() as db:
            if not execute_portable(db,"SELECT 1 FROM bnet_rosters WHERE guild_id=? AND enabled=1 AND fetched=?",
                              (gid,snapshot["exportedAt"])).fetchone():
                break
            # The module may have been disabled after the batch was assembled.
            # Do not start another loot-only equipment refresh in that case.
            if character_class is not None and execute_portable(db,
                    "SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='loot'",
                    (gid,)).fetchone():
                continue
        if character_class is None:
            section_data(connect,realm,name,"professions",background=True)
        else:
            equipment(connect,realm,name,character_class,background=True)
    # Optional background stats: one candidate per tick, same shared budget and cooldown.
    if os.environ.get("GUILDWATCH_HISTORY_BACKGROUND")=="1":
        with connect() as db:
            enabled=execute_portable(db,"SELECT 1 FROM bnet_rosters WHERE guild_id=? AND enabled=1 AND fetched=?",(gid,snapshot["exportedAt"])).fetchone()
            states={(r,s):(f or 0,a or 0) for r,s,f,a in execute_portable(db,"""SELECT p.region,p.slug,p.fetched,a.attempted FROM armory_sections p LEFT JOIN armory_section_attempt a USING(region,slug,section) WHERE p.section=\'statistics\' UNION ALL SELECT a.region,a.slug,0,a.attempted FROM armory_section_attempt a WHERE a.section=\'statistics\' AND NOT EXISTS(SELECT 1 FROM armory_sections p WHERE p.region=a.region AND p.slug=a.slug AND p.section=a.section)""")}
        eligible=[]
        if enabled:
            for char in snapshot["characters"]:
                key=identity(realm,char["name"])
                if key:
                    f,a=states.get(key,(0,0))
                    if now-f>=21600 and now-a>=900:eligible.append((a,f,char["name"]))
        if eligible:section_data(connect,realm,sorted(eligible)[0][2],"statistics",background=True)
    from recipe_assets import refresh_recipe_products
    refresh_recipe_products(connect)


def run(should_continue, logger, connect):
    from diagnostics import report
    while should_continue():
        try:
            refresh_once(connect)
            report(connect,"armory_worker","ok")
        except database_errors() + (ValueError, KeyError) as exc:
            report(connect,"armory_worker","error")
            logger.warning("Background Armory refresh failed (%s)", type(exc).__name__)
        time.sleep(20)
