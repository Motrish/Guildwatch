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
LIVE_POLL_SECONDS = 300
IDLE_POLL_SECONDS = 900
RECENT_SECONDS = 1800
STALE_SECONDS = 600


class ContractError(ValueError):
    """Fixed error codes; never includes untrusted provider response text."""


def obj(value):
    if not isinstance(value, dict):
        raise ContractError("object")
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
        positive_id(self.guild_id)
        object.__setattr__(self, "realm_slug", slug(self.realm_slug))
        object.__setattr__(self, "region_slug", slug(self.region_slug))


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


def parse_report(raw, identity, zones, expected_code=None):
    raw = obj(raw)
    if raw.get("visibility") != "public":
        raise ContractError("public_report_required")
    code = report_code(raw.get("code"))
    if expected_code is not None and code != expected_code:
        raise ContractError("report_code_mismatch")
    guild = obj(raw.get("guild"))
    server = obj(guild.get("server"))
    actual = GuildIdentity(guild.get("id"), server.get("slug"), obj(server.get("region")).get("slug"))
    if actual != identity:
        raise ContractError("guild_mismatch")
    zone = obj(raw.get("zone"))
    zone_id = positive_id(zone.get("id"))
    if zone_id not in zones:
        raise ContractError("zone_not_verified")
    start = number(raw.get("startTime"))
    end = number(raw.get("endTime"))
    if end < start:
        raise ContractError("report_time")
    return Report(code, actual, zone_id, text_value(zone.get("name")), start, end)


def list_value(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ContractError("list")
    return value


def parse_fights(raw, report):
    fights = {}
    for value in list_value(raw, 5000):
        v = obj(value)
        encounter = v.get("encounterID")
        if type(encounter) is not int or not 0 <= encounter <= 2147483647:
            raise ContractError("encounter")
        if encounter == 0:  # trash/short pulls without a confirmed boss encounter
            continue
        fight_id = positive_id(v.get("id"))
        start, end = number(v.get("startTime")), number(v.get("endTime"))
        if end < start or end > report.end_ms - report.start_ms:
            raise ContractError("fight_time")
        difficulty = v.get("difficulty")
        if difficulty is not None:
            positive_id(difficulty)
        health = v.get("bossPercentage")
        if health is not None:
            number(health, 100)
        ids = list_value(v["friendlyPlayers"], 500) if v.get("friendlyPlayers") is not None else []
        ids = [positive_id(x) for x in ids]
        if len(set(ids)) != len(ids):
            raise ContractError("participant_duplicate")
        specs = v.get("friendlySpecs")
        # A partial array must never be zipped against the wrong player.
        if not isinstance(specs, list) or len(specs) != len(ids):
            specs = [None] * len(ids)
        specs = [text_value(s) if isinstance(s, str) and s.strip() else None for s in specs]
        fight = Fight(report.code, fight_id, encounter, text_value(v.get("name")), difficulty,
                      report.start_ms + start, report.start_ms + end,
                      nullable_bool(v.get("inProgress")), nullable_bool(v.get("kill")), health,
                      tuple(zip(ids, specs)))
        if fight_id in fights:
            if fights[fight_id] != fight:
                raise ContractError("fight_conflict")
            continue
        fights[fight_id] = fight
    return tuple(sorted(fights.values(), key=lambda f: (f.end_ms, f.fight_id), reverse=True))


def parse_actors(raw, code):
    actors = {}
    for value in list_value(obj(raw).get("actors"), 5000):
        v = obj(value)
        if v.get("type") != "Player":
            continue
        actor_id = positive_id(v.get("id"))
        game_id = v.get("gameID")
        if game_id is not None:
            number(game_id)
        server = v.get("server")
        actor = Actor(code, actor_id, text_value(v.get("name")),
                      text_value(server) if server else None, game_id)
        if actor_id in actors and actors[actor_id] != actor:
            raise ContractError("actor_conflict")
        actors[actor_id] = actor
    return tuple(actors.values())


def get_report(client, code, identity, zones):
    code = report_code(code)
    data = client.query(DETAIL_QUERY, {"code": code})
    raw = obj(obj(data.get("reportData")).get("report"))
    report = parse_report(raw, identity, zones, code)
    return report, parse_fights(raw.get("fights"), report), parse_actors(raw.get("masterData"), code)


def get_page(client, identity, zone, page, start_ms, end_ms):
    positive_id(zone)
    positive_id(page)
    number(start_ms)
    number(end_ms)
    if end_ms < start_ms:
        raise ContractError("report_time")
    data = client.query(PAGE_QUERY, {"guild": identity.guild_id, "zone": zone,
                                     "page": page, "start": start_ms, "end": end_ms})
    raw = obj(obj(data.get("reportData")).get("reports"))
    current = raw.get("current_page")
    more = raw.get("has_more_pages")
    if type(current) is not int or current != page or type(more) is not bool:
        raise ContractError("pagination")
    reports = {}
    skipped = 0
    for value in list_value(raw.get("data"), PAGE_SIZE):
        try:
            report = parse_report(value, identity, {zone})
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
    data = client.query(METRIC_QUERY, {"code": report.code, "fight": fight.fight_id})
    raw = obj(obj(data.get("reportData")).get("report"))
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
