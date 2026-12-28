"""Inactive, pure presentation projection for the proposed WCL dashboard.

No provider access, persistence, route, dashboard registration, or authorization
decision. The eventual caller must check the module, raid ACL and report
visibility afresh; a transient provider failure is not proof of authorization.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

from warcraft_logs_contract import (
    ContractError, Fight, GuildIdentity, Report, live_hint, number,
    positive_id, report_code, text_value,
)

MAX_SNAPSHOTS = 100
MAX_CARDS = 6
COPY = {
    "de": {
        "title": "Live-Raids", "live": "Live", "recent": "Kürzlich aktiv",
        "stale": "Veraltet", "updated": "Aktualisiert", "now": "gerade eben",
        "minutes": "vor {minutes} Min.", "attempts": "Letzte Bossversuche",
        "empty": "Noch keine abgeschlossenen Bossversuche.", "kill": "Kill",
        "wipe": "Wipe", "health": "Boss-HP", "unknown": "unbekannt",
        "open_live": "Live-Report öffnen", "open": "Warcraft-Logs-Report öffnen",
        "more": "{count} weitere Reports", "stale_note": "Kein bestätigter Live-Stand.",
    },
    "en": {
        "title": "Live raids", "live": "Live", "recent": "Recently active",
        "stale": "Stale", "updated": "Updated", "now": "just now",
        "minutes": "{minutes} min ago", "attempts": "Latest boss attempts",
        "empty": "No completed boss attempts yet.", "kill": "Kill",
        "wipe": "Wipe", "health": "Boss HP", "unknown": "unknown",
        "open_live": "Open live report", "open": "Open Warcraft Logs report",
        "more": "{count} more reports", "stale_note": "Live status not confirmed.",
    },
}


@dataclass(frozen=True)
class DashboardSnapshot:
    report: Report
    fights: tuple[Fight, ...]
    observed_ms: float
    # True only after a fresh public-scope verification by the eventual caller.
    # This is deliberately separate from a previously parsed Report object.
    public_scope_confirmed: bool


def _percent(value, language):
    number(value, 100)
    if 0 < value < 0.01:
        display = "<0.01"
    elif 99.99 < value < 100:
        display = ">99.99"
    else:
        display = f"{value:.2f}".rstrip("0").rstrip(".")
    return display.replace(".", ",") if language == "de" else display


def _card(snapshot, identity, zones, now_ms, language):
    if snapshot.public_scope_confirmed is not True:
        return None
    report = snapshot.report
    if not isinstance(report, Report) or report.guild != identity:
        return None
    report_code(report.code)
    positive_id(report.zone_id)
    if report.zone_id not in zones:
        return None
    text_value(report.zone_name)
    number(report.start_ms)
    number(report.end_ms)
    if report.end_ms < report.start_ms or not isinstance(snapshot.fights, tuple) or len(snapshot.fights) > 5000:
        raise ContractError("dashboard_snapshot")
    # Validate attempt identifiers and timestamps even for synthetic/cached data.
    # The actual provider parse already enforces these constraints.
    seen = set()
    for fight in snapshot.fights:
        if not isinstance(fight, Fight) or fight.report_code != report.code:
            raise ContractError("fight_report")
        positive_id(fight.fight_id)
        positive_id(fight.encounter_id)
        text_value(fight.name)
        number(fight.start_ms)
        number(fight.end_ms)
        if not report.start_ms <= fight.start_ms <= fight.end_ms <= report.end_ms or fight.fight_id in seen:
            raise ContractError("dashboard_fight")
        if any(value is not None and type(value) is not bool for value in (fight.in_progress, fight.kill)):
            raise ContractError("dashboard_fight")
        if fight.boss_health_percent is not None:
            number(fight.boss_health_percent, 100)
        seen.add(fight.fight_id)
    hint = live_hint(report, snapshot.fights, now_ms=now_ms, observed_ms=snapshot.observed_ms)
    if hint["state"] == "inactive":
        return None
    labels = COPY[language]
    age_minutes = int((now_ms - snapshot.observed_ms) // 60000)
    observed = datetime.fromtimestamp(snapshot.observed_ms / 1000, tz=timezone.utc)
    attempts = []
    for row in hint["attempts"]:
        health = row["wipe_health_percent"]
        attempts.append({
            "boss": row["boss"], "outcome": row["outcome"], "health": health,
            "health_display": None if health is None else _percent(health, language),
        })
    return {
        "zone": report.zone_name, "state": hint["state"], "report_url": report.url,
        "observed_iso": observed.isoformat(timespec="seconds"),
        "observed_utc": observed.strftime("%Y-%m-%d %H:%M UTC"),
        "age": labels["now"] if age_minutes == 0 else labels["minutes"].format(minutes=age_minutes),
        "attempts": attempts,
    }


def dashboard_projection(identity, zones, snapshots, *, now_ms, module_enabled, can_view_raids, language="de"):
    """Build cards only from independently authorized, normalized public reports.

    No widget at all if the module or raid permission is absent, scope is
    revoked, a snapshot is invalid, or the report is inactive. Duplicate report
    codes suppress all copies (including a possibly revoked copy). Reports
    are never merged by zone/title. Off/denied returns before reading inputs.
    """
    language = "en" if language == "en" else "de"
    labels = COPY[language].copy()
    empty = {"labels": labels, "cards": (), "more": ""}
    if module_enabled is not True or can_view_raids is not True:
        return empty
    if not isinstance(identity, GuildIdentity) or not isinstance(zones, (set, frozenset)) or not zones:
        return empty
    if not isinstance(snapshots, (list, tuple)) or len(snapshots) > MAX_SNAPSHOTS:
        return empty
    try:
        number(now_ms)
        for zone in zones:
            positive_id(zone)
    except ContractError:
        return empty
    candidates = []
    for snapshot in snapshots:
        if not isinstance(snapshot, DashboardSnapshot) or not isinstance(snapshot.report, Report):
            continue
        try:
            code = report_code(snapshot.report.code)
        except ContractError:
            continue
        candidates.append((code, snapshot))
    counts = Counter(code for code, _ in candidates)
    cards = []
    ranks = {"live": 0, "recent": 1, "stale": 2}
    for code, snapshot in candidates:
        if counts[code] != 1:
            continue
        try:
            card = _card(snapshot, identity, zones, now_ms, language)
        except (ContractError, OverflowError, OSError, ValueError):
            continue
        if card is not None:
            cards.append((ranks[card["state"]], -snapshot.observed_ms, code, card))
    cards.sort(key=lambda row: row[:3])
    return {"labels": labels, "cards": tuple(row[3] for row in cards[:MAX_CARDS]),
            "more": labels["more"].format(count=len(cards) - MAX_CARDS) if len(cards) > MAX_CARDS else ""}
