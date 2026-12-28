"""Pure WCL view-model foundations for phases 5–7, fixture-only for now.

Inputs must already be public, scope-checked and authorized by Guildwatch.
These functions deliberately do not implement database writes or ACLs.
"""
from dataclasses import dataclass

from warcraft_logs_contract import ContractError, Fight, GuildIdentity, Report, number


def scoped_fights(identity, reports):
    """Deduplicate stable report/fight IDs; never merge based on names."""
    seen = {}
    for report, fights in reports:
        if report.guild != identity:
            raise ContractError("guild_mismatch")
        for fight in fights:
            if fight.report_code != report.code:
                raise ContractError("fight_report")
            key = (report.code, fight.fight_id)
            pair = (report, fight)
            if key in seen and seen[key] != pair:
                raise ContractError("fight_conflict")
            seen[key] = pair
    return tuple(seen.values())


def progression(identity, reports):
    """First/last *observed* kill per zone/encounter/difficulty.

    Do not calculate a total, completeness, or kill count across overlapping
    uploads. Difficulty=None remains separate; no inferred tier/phase.
    """
    groups = {}
    for report, fight in scoped_fights(identity, reports):
        if fight.outcome != "kill":
            continue
        key = (report.zone_id, fight.encounter_id, fight.difficulty)
        groups.setdefault(key, []).append((report, fight))
    result = []
    for (zone_id, encounter_id, difficulty), pairs in groups.items():
        first = min(pairs, key=lambda p: (p[1].end_ms, p[0].code, p[1].fight_id))
        last = max(pairs, key=lambda p: (p[1].end_ms, p[0].code, p[1].fight_id))
        result.append({"zone_id": zone_id, "encounter_id": encounter_id, "difficulty": difficulty,
                       "boss": last[1].name, "first_observed_kill_ms": first[1].end_ms,
                       "last_observed_kill_ms": last[1].end_ms, "first_report_url": first[0].url,
                       "last_report_url": last[0].url, "boss_total": None})
    return sorted(result, key=lambda r: (r["zone_id"], r["encounter_id"],
                                         r["difficulty"] if r["difficulty"] is not None else -1))


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    guild: GuildIdentity
    zone_id: int
    start_ms: float
    end_ms: float
    confirmed_character_keys: frozenset[str]
    # Provided by the existing calendar authorization and deletion checks.
    visible: bool
    deleted: bool


def _confirmed_participants(fight, mappings):
    # Mapping is a verified, current (report code, actor ID) -> local character
    # key association. Caller must supply ONLY confirmed rows of this guild.
    return [(mappings[(fight.report_code, actor_id)], spec)
            for actor_id, spec in fight.participants
            if (fight.report_code, actor_id) in mappings]


def calendar_candidates(report: Report, fights: tuple[Fight, ...], mappings, events):
    """Suggestions only; never confirm, mutate an event, or choose a winner."""
    participants = {key for _, fight in scoped_fights(report.guild, [(report, fights)])
                    for key, _ in _confirmed_participants(fight, mappings)}
    result = []
    for event in events:
        if event.visible is not True or event.deleted is not False:
            continue
        if event.guild != report.guild or event.zone_id != report.zone_id:
            continue
        number(event.start_ms)
        number(event.end_ms)
        if event.end_ms <= event.start_ms:
            raise ContractError("event_time")
        # A report must overlap the normalized UTC event interval.
        if report.end_ms <= event.start_ms or report.start_ms >= event.end_ms:
            continue
        overlap = len(participants.intersection(event.confirmed_character_keys))
        if overlap:
            result.append({"event_id": event.event_id, "participant_overlap": overlap})
    return sorted(result, key=lambda r: (-r["participant_overlap"], r["event_id"]))


def character_history(identity, reports, mappings, character_key):
    """History for confirmed report-local actor mappings only.

    No name matching; absent metrics are explicitly unknown until the live
    Phase 4 contract has been verified. Pagination/access is a caller task.
    """
    result = []
    for report, fight in scoped_fights(identity, reports):
        if fight.outcome not in ("kill", "wipe"):
            continue
        specs = [spec for key, spec in _confirmed_participants(fight, mappings) if key == character_key]
        if not specs:
            continue
        if len(specs) != 1:  # overlapping actor mappings require review
            continue
        result.append({"report_code": report.code, "fight_id": fight.fight_id, "zone_id": report.zone_id,
                       "encounter_id": fight.encounter_id, "boss": fight.name, "end_ms": fight.end_ms,
                       "outcome": fight.outcome, "spec": specs[0], "report_url": report.url,
                       "dps": None, "hps": None, "parse_percent": None})
    return sorted(result, key=lambda r: (r["end_ms"], r["report_code"], r["fight_id"]), reverse=True)
