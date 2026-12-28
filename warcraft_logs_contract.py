"""Read-only WCL candidate contract. No worker, persistence or activation.

The queries use documented v2 fields. Their Forever compatibility must be
checked with an authenticated public report before wiring them to runtime.
"""
from dataclasses import dataclass
import re

QUOTA = "rateLimitData { limitPerHour pointsSpentThisHour pointsResetIn }"
IDENTITY_FIELDS = "code visibility zone { id name } guild { id server { slug region { slug } } } startTime endTime"
FIGHT_FIELDS = "id encounterID name difficulty startTime endTime inProgress kill bossPercentage friendlyPlayers friendlySpecs"
DETAIL_QUERY = (
    "query GuildwatchReport($code: String!) { " + QUOTA
    + " reportData { report(code: $code, allowUnlisted: false) { "
    + IDENTITY_FIELDS + " fights { " + FIGHT_FIELDS + " } "
    + 'masterData { actors(type: "Player") { id gameID name server type } } } } }'
)
PUBLIC_PROBE_QUERY = (
    "query ForeverPublicSample($code: String!) { " + QUOTA
    + " reportData { report(code: $code, allowUnlisted: false) { code visibility zone { id name } } } }"
)
PAGE_SIZE = 10
PAGE_QUERY = (
    "query GuildwatchReports($guild: Int!, $zone: Int!, $page: Int!, $start: Float!, $end: Float!) { "
    + QUOTA + " reportData { reports(guildID: $guild, zoneID: $zone, page: $page, limit: 10, "
    "startTime: $start, endTime: $end) { current_page has_more_pages data { "
    + IDENTITY_FIELDS + " } } } }"
)
METRIC_QUERY = (
    "query GuildwatchMetricShape($code: String!, $fight: Int!) { " + QUOTA
    + " reportData { report(code: $code, allowUnlisted: false) { " + IDENTITY_FIELDS
    + " damage: table(fightIDs: [$fight], dataType: DamageDone) "
    "healing: table(fightIDs: [$fight], dataType: Healing) "
    "rankings(fightIDs: [$fight]) } } }"
)
MAX_INTEGER = (1 << 53) - 1
FOREVER_ONYXIA_ZONE = 3001
FOREVER_BARROW_DEEPS_ZONE = 3003
# Explicit candidate zones for isolated acceptance; never infer or auto-expand.
FOREVER_ACCEPTANCE_ZONES = frozenset((FOREVER_ONYXIA_ZONE, FOREVER_BARROW_DEEPS_ZONE))
LIVE_POLL_SECONDS = 300
IDLE_POLL_SECONDS = 900
RECENT_SECONDS = 1800
STALE_SECONDS = 600


class ContractError(ValueError):
    """Fixed error codes and code-owned field paths, never provider values."""

    def __init__(self, code, field_path=None):
        super().__init__(code)
        self.field_path = field_path


def checked(field_path, validator, *args):
    """Attach a static schema path to an existing fixed validation error."""
    try:
        return validator(*args)
    except ContractError as exc:
        raise ContractError(str(exc), exc.field_path or field_path) from None


def obj(value):
    if not isinstance(value, dict):
        raise ContractError("object")
    return value


def acceptance_zone(value):
    if type(value) is not int or value not in FOREVER_ACCEPTANCE_ZONES:
        raise ContractError("zone_not_verified", "expected_zone_id")
    return value


def positive_id(value):
    if type(value) is not int or not 0 < value <= 2147483647:
        raise ContractError("id")
    return value


def number(value, maximum=MAX_INTEGER):
    # The comparison also rejects NaN, infinity and oversized Python integers
    # without converting an untrusted integer to float.
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ContractError("number")
    return value


def text_value(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ContractError("text")
    return value


def slug(value):
    value = text_value(value)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", value):
        raise ContractError("slug")
    return value.casefold()


def report_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]{16}", value):
        raise ContractError("report_code")
    return value


def nullable_bool(value):
    if value is not None and type(value) is not bool:
        raise ContractError("boolean")
    return value


@dataclass(frozen=True)
class GuildIdentity:
    guild_id: int
    realm_slug: str
    region_slug: str

    def __post_init__(self):
        checked("guild.id", positive_id, self.guild_id)
        object.__setattr__(self, "realm_slug", checked("guild.server.slug", slug, self.realm_slug))
        object.__setattr__(self, "region_slug", checked("guild.server.region.slug", slug, self.region_slug))


@dataclass(frozen=True)
class Report:
    code: str
    guild: GuildIdentity
    zone_id: int
    zone_name: str
    start_ms: float
    end_ms: float

    @property
    def url(self):
        return "https://forever.warcraftlogs.com/reports/" + self.code


@dataclass(frozen=True)
class Fight:
    report_code: str
    fight_id: int
    encounter_id: int
    name: str
    difficulty: int | None
    start_ms: float
    end_ms: float
    in_progress: bool | None
    kill: bool | None
    boss_health_percent: float | None
    participants: tuple[tuple[int, str | None], ...]

    @property
    def outcome(self):
        if self.in_progress is True:
            return "in_progress"
        if self.in_progress is not False or self.kill is None:
            return "unknown"
        return "kill" if self.kill else "wipe"


@dataclass(frozen=True)
class Actor:
    # IDs are report-local. gameID is not presumed to be a globally stable
    # Blizzard character identifier.
    report_code: str
    actor_id: int
    name: str
    server: str | None
    game_id: int | float | None


def parse_report(raw, identity, zones, expected_code=None, *, root="reportData.report"):
    raw = checked(root, obj, raw)
    if raw.get("visibility") != "public":
        raise ContractError("public_report_required", root + ".visibility")
    code = checked(root + ".code", report_code, raw.get("code"))
    if expected_code is not None and code != expected_code:
        raise ContractError("report_code_mismatch", root + ".code")
    if raw.get("guild") is None:
        raise ContractError("guild_required", root + ".guild")
    guild = checked(root + ".guild", obj, raw.get("guild"))
    server = checked(root + ".guild.server", obj, guild.get("server"))
    region = checked(root + ".guild.server.region", obj, server.get("region"))
    actual = GuildIdentity(
        checked(root + ".guild.id", positive_id, guild.get("id")),
        checked(root + ".guild.server.slug", slug, server.get("slug")),
        checked(root + ".guild.server.region.slug", slug, region.get("slug")),
    )
    if actual != identity:
        # Distinguish the mismatching identity field without disclosing its value.
        field = ("guild.id" if actual.guild_id != identity.guild_id else
                 "guild.server.slug" if actual.realm_slug != identity.realm_slug else
                 "guild.server.region.slug")
        raise ContractError("guild_mismatch", root + "." + field)
    zone = checked(root + ".zone", obj, raw.get("zone"))
    zone_id = checked(root + ".zone.id", positive_id, zone.get("id"))
    if zone_id not in FOREVER_ACCEPTANCE_ZONES or zone_id not in zones:
        raise ContractError("zone_not_verified", root + ".zone.id")
    start = checked(root + ".startTime", number, raw.get("startTime"))
    end = checked(root + ".endTime", number, raw.get("endTime"))
    if end < start:
        raise ContractError("report_time", root + ".endTime")
    return Report(code, actual, zone_id, checked(root + ".zone.name", text_value, zone.get("name")), start, end)


def list_value(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ContractError("list")
    return value


def parse_fights(raw, report):
    fights = {}
    root = "reportData.report.fights"
    for value in checked(root, list_value, raw, 5000):
        v = checked(root + "[]", obj, value)
        encounter = v.get("encounterID")
        if type(encounter) is not int or not 0 <= encounter <= 2147483647:
            raise ContractError("encounter", root + "[].encounterID")
        if encounter == 0:  # trash/short pulls without a confirmed boss encounter
            continue
        fight_id = checked(root + "[].id", positive_id, v.get("id"))
        start = checked(root + "[].startTime", number, v.get("startTime"))
        end = checked(root + "[].endTime", number, v.get("endTime"))
        if end < start or end > report.end_ms - report.start_ms:
            raise ContractError("fight_time", root + "[].endTime")
        difficulty = v.get("difficulty")
        if difficulty is not None:
            checked(root + "[].difficulty", positive_id, difficulty)
        health = v.get("bossPercentage")
        if health is not None:
            checked(root + "[].bossPercentage", number, health, 100)
        ids = checked(root + "[].friendlyPlayers", list_value, v["friendlyPlayers"], 500) if v.get("friendlyPlayers") is not None else []
        ids = [checked(root + "[].friendlyPlayers[]", positive_id, x) for x in ids]
        if len(set(ids)) != len(ids):
            raise ContractError("participant_duplicate", root + "[].friendlyPlayers")
        specs = v.get("friendlySpecs")
        # A partial array must never be zipped against the wrong player.
        if not isinstance(specs, list) or len(specs) != len(ids):
            specs = [None] * len(ids)
        specs = [checked(root + "[].friendlySpecs[]", text_value, s) if isinstance(s, str) and s.strip() else None for s in specs]
        fight = Fight(report.code, fight_id, encounter, checked(root + "[].name", text_value, v.get("name")), difficulty,
                      report.start_ms + start, report.start_ms + end,
                      checked(root + "[].inProgress", nullable_bool, v.get("inProgress")),
                      checked(root + "[].kill", nullable_bool, v.get("kill")), health,
                      tuple(zip(ids, specs)))
        if fight_id in fights:
            if fights[fight_id] != fight:
                raise ContractError("fight_conflict", root + "[].id")
            continue
        fights[fight_id] = fight
    return tuple(sorted(fights.values(), key=lambda f: (f.end_ms, f.fight_id), reverse=True))


def parse_actors(raw, code):
    actors = {}
    root = "reportData.report.masterData"
    master = checked(root, obj, raw)
    for value in checked(root + ".actors", list_value, master.get("actors"), 5000):
        v = checked(root + ".actors[]", obj, value)
        if v.get("type") != "Player":
            continue
        actor_id = checked(root + ".actors[].id", positive_id, v.get("id"))
        game_id = v.get("gameID")
        if game_id is not None:
            checked(root + ".actors[].gameID", number, game_id)
        server = v.get("server")
        actor = Actor(code, actor_id, checked(root + ".actors[].name", text_value, v.get("name")),
                      checked(root + ".actors[].server", text_value, server) if server else None, game_id)
        if actor_id in actors and actors[actor_id] != actor:
            raise ContractError("actor_conflict", root + ".actors[].id")
        actors[actor_id] = actor
    return tuple(actors.values())


def report_object(data):
    data = checked("data", obj, data)
    container = checked("reportData", obj, data.get("reportData"))
    return checked("reportData.report", obj, container.get("report"))


def verify_public_sample(client, code, expected_zone):
    """Isolated public probe, exact allowlisted zone; never changes runtime settings."""
    code = checked("reportData.report.code", report_code, code)
    expected_zone = acceptance_zone(expected_zone)
    raw = report_object(client.query(PUBLIC_PROBE_QUERY, {"code": code}))
    if raw.get("visibility") != "public":
        raise ContractError("public_report_required", "reportData.report.visibility")
    if raw.get("code") != code:
        raise ContractError("report_code_mismatch", "reportData.report.code")
    zone = checked("reportData.report.zone", obj, raw.get("zone"))
    if type(zone.get("id")) is not int or zone["id"] != expected_zone:
        raise ContractError("zone_not_verified", "reportData.report.zone.id")
    return True


def get_report(client, code, identity, zones):
    code = report_code(code)
    data = client.query(DETAIL_QUERY, {"code": code})
    raw = report_object(data)
    report = parse_report(raw, identity, zones, code)
    return report, parse_fights(raw.get("fights"), report), parse_actors(raw.get("masterData"), code)


def get_page(client, identity, zone, page, start_ms, end_ms):
    acceptance_zone(zone)
    positive_id(page)
    number(start_ms)
    number(end_ms)
    if end_ms < start_ms:
        raise ContractError("report_time")
    data = client.query(PAGE_QUERY, {"guild": identity.guild_id, "zone": zone,
                                     "page": page, "start": start_ms, "end": end_ms})
    data = checked("data", obj, data)
    container = checked("reportData", obj, data.get("reportData"))
    raw = checked("reportData.reports", obj, container.get("reports"))
    current = raw.get("current_page")
    more = raw.get("has_more_pages")
    if type(current) is not int or current != page or type(more) is not bool:
        raise ContractError("pagination", "reportData.reports")
    reports = {}
    skipped = 0
    for value in checked("reportData.reports.data", list_value, raw.get("data"), PAGE_SIZE):
        try:
            report = parse_report(value, identity, {zone}, root="reportData.reports.data[]")
        except ContractError:
            skipped += 1
            continue
        if report.code in reports and reports[report.code] != report:
            raise ContractError("report_conflict")
        reports[report.code] = report
    return tuple(reports.values()), more, skipped


def live_hint(report, fights, *, now_ms, observed_ms):
    """Read-model only: no network or new inferred kill/health data.

    Caller must provide a freshly authorized public report and revalidate
    visibility before showing any cached results. Recent upload alone does
    not establish that a raid is still running.
    """
    number(now_ms)
    number(observed_ms)
    if observed_ms > now_ms or report.end_ms > observed_ms:
        raise ContractError("observation_time")
    if any(f.report_code != report.code for f in fights):
        raise ContractError("fight_report")
    if now_ms - report.end_ms > RECENT_SECONDS * 1000:
        state = "inactive"
    elif now_ms - observed_ms > STALE_SECONDS * 1000:
        state = "stale"
    elif any(f.in_progress is True and now_ms - f.end_ms <= STALE_SECONDS * 1000 for f in fights):
        state = "live"
    else:
        state = "recent"
    # Latest completed known boss attempts only. No in-progress/unknown fight
    # may appear as a wipe, and no fabricated percent for missing health.
    recent = sorted((f for f in fights if f.outcome in ("kill", "wipe")),
                    key=lambda f: (f.end_ms, f.fight_id), reverse=True)[:3]
    if state == "inactive":
        recent = []
    return {"state": state, "poll_seconds": LIVE_POLL_SECONDS if state in ("live", "recent") else IDLE_POLL_SECONDS,
            "observed_ms": observed_ms, "report_url": report.url if state != "inactive" else None,
            "attempts": [{"fight_id": f.fight_id, "boss": f.name, "outcome": f.outcome,
                          "wipe_health_percent": f.boss_health_percent if f.outcome == "wipe" else None,
                          "ended_ms": f.end_ms} for f in recent]}


def metric_shape(client, report, fight):
    if fight.report_code != report.code or fight.outcome != "kill":
        raise ContractError("completed_kill_required")
    acceptance_zone(report.zone_id)
    data = client.query(METRIC_QUERY, {"code": report.code, "fight": fight.fight_id})
    raw = report_object(data)
    parse_report(raw, report.guild, {report.zone_id}, report.code)
    # JSON response structure is not an automatically validated ranking.
    # Return only the container kind and non-emptiness, not actor data.
    def kind(value):
        if value is None:
            return "unavailable"
        if isinstance(value, (dict, list)):
            return ("object" if isinstance(value, dict) else "array") if value else "empty"
        return "unsupported"
    return {name: kind(raw.get(name)) for name in ("damage", "healing", "rankings")}
