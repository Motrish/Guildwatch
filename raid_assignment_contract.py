"""Inactive, pure validation contract for the Raid Assignment Manager.

No database, network, Flask, or runtime registration. Callers must obtain the
event, candidates, lead authorizations and explicit reserve admissions under
the existing raid write lock, using the existing permission resolver.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import TypeAlias

MemberKey: TypeAlias = int | str
ROLES = frozenset(("T", "H", "D", "M", "R"))
ATTENDING = frozenset((1, 3, 6, 9))
RESERVE = 5
_GUEST_KEY = re.compile(r"guest-[0-9a-f]{64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class InvalidAssignment(ValueError):
    """Stable non-personal error code; never interpolate untrusted IDs."""


def _require(condition, code):
    if not condition:
        raise InvalidAssignment(code)


def _key(value):
    return ((type(value) is int and 0 < value <= 2**63 - 1)
            or (type(value) is str and _GUEST_KEY.fullmatch(value) is not None))


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


@dataclass(frozen=True)
class RaidLimit:
    """One raid's hard capacity and role maxima; zero means unlimited."""

    number: int
    capacity: int
    limits: tuple[tuple[str, int], ...] = ()
    lead: int | None = None

    def __post_init__(self):
        _require(_integer(self.number, 1, 2), "raid_number")
        _require(_integer(self.capacity, 1, 40), "raid_capacity")
        _require(type(self.limits) is tuple, "role_limits")
        seen = set()
        for item in self.limits:
            _require(type(item) is tuple and len(item) == 2, "role_limits")
            role, limit = item
            _require(type(role) is str and role in ROLES and role not in seen,
                     "role_limits")
            _require(_integer(limit, 0, self.capacity), "role_limits")
            seen.add(role)
        _require(self.lead is None or (type(self.lead) is int and _key(self.lead)),
                 "lead_identity")


@dataclass(frozen=True)
class Candidate:
    """Server-resolved signup identity and role; not a client assertion.

    Character key must be canonical within the event's guild/realm scope.
    Different signup identities sharing a character may not both be planned.
    Spec is the server-validated planned spec (explicitly selected if changed).
    """

    member: MemberKey
    character: str
    role: str
    spec: str
    status: int

    def __post_init__(self):
        _require(_key(self.member), "member_identity")
        _require(type(self.character) is str and 0 < len(self.character) <= 256
                 and self.character == self.character.strip()
                 and self.character.isprintable(), "character_identity")
        _require(type(self.role) is str and self.role in ROLES, "role")
        _require(type(self.spec) is str and len(self.spec) <= 100
                 and (not self.spec or self.spec.isprintable()), "spec")
        _require(type(self.status) is int and self.status in
                 ATTENDING | frozenset((2, RESERVE, 8)), "status")


@dataclass(frozen=True)
class Placement:
    """A positive slot is raid-local; (0, 0) is the common reserve."""

    member: MemberKey
    raid: int
    slot: int

    def __post_init__(self):
        _require(_key(self.member), "member_identity")
        _require(_integer(self.raid, 0, 2) and _integer(self.slot, 0, 40),
                 "placement")
        _require((self.raid == 0) == (self.slot == 0), "placement")


def _layout(raids):
    raids = tuple(raids)
    _require(len(raids) in (1, 2) and all(type(r) is RaidLimit for r in raids),
             "raid_count")
    _require({r.number for r in raids} == set(range(1, len(raids) + 1)),
             "raid_number")
    if len(raids) == 2:
        _require(all(r.lead is not None for r in raids), "lead_required")
        _require(raids[0].lead != raids[1].lead, "duplicate_lead")
    return raids


def validate_layout(raids, candidates, placements, *, authorized_leads=(),
                    admitted_reserves=(), locked=()):
    """Validate a whole plan, never partition A and B independently.

    Missing ordinary candidates are permissible in a draft. The publication
    service must additionally check completeness/warnings according to its
    explicit policy. Reserve admissions and lead permissions must be freshly
    determined by the authorized service. Nothing here mutates signups.
    Return canonical immutable placements, or raise a stable error code.
    """
    raids = _layout(raids)
    limits = {r.number: r for r in raids}
    candidates = tuple(candidates)
    _require(all(type(c) is Candidate for c in candidates), "candidates")
    roster = {c.member: c for c in candidates}
    _require(len(roster) == len(candidates), "duplicate_candidate")
    authorized_leads = frozenset(authorized_leads)
    admitted_reserves = frozenset(admitted_reserves)
    _require(all(type(x) is int and _key(x) for x in authorized_leads),
             "lead_identity")
    _require(all(_key(x) and x in roster and roster[x].status == RESERVE
                 for x in admitted_reserves), "reserve_admission")
    placements = tuple(placements)
    _require(all(type(p) is Placement for p in placements), "placements")
    by_member = {}
    characters = set()
    slots = set()
    role_counts = {r.number: {} for r in raids}
    for p in placements:
        _require(p.member not in by_member, "duplicate_member")
        _require(p.member in roster, "unknown_member")
        c = roster[p.member]
        _require(c.status in ATTENDING or c.status == RESERVE, "ineligible")
        _require(c.character not in characters, "duplicate_character")
        characters.add(c.character)
        by_member[p.member] = p
        if not p.raid:
            continue
        _require(p.raid in limits and p.slot <= limits[p.raid].capacity,
                 "raid_capacity")
        _require(c.status != RESERVE or c.member in admitted_reserves,
                 "reserve_not_admitted")
        seat = (p.raid, p.slot)
        _require(seat not in slots, "duplicate_slot")
        slots.add(seat)
        counts = role_counts[p.raid]
        counts[c.role] = counts.get(c.role, 0) + 1

    for r in raids:
        counts = role_counts[r.number]
        for role, limit in r.limits:
            actual = (sum(counts.get(k, 0) for k in ("D", "M", "R"))
                      if role == "D" else counts.get(role, 0))
            _require(not limit or actual <= limit, "role_limit")
        if r.lead is not None:
            _require(r.lead in authorized_leads and r.lead in roster,
                     "lead_not_authorized")
            _require(roster[r.lead].status in ATTENDING, "lead_not_attending")
            _require(r.lead in by_member and by_member[r.lead].raid == r.number,
                     "lead_not_placed")
    seen_locks = set()
    for p in locked:
        _require(type(p) is Placement and p.member not in seen_locks, "lock")
        seen_locks.add(p.member)
        _require(by_member.get(p.member) == p, "locked_placement")
    return tuple(sorted(placements, key=lambda p:
                        (p.raid == 0, p.raid, p.slot, str(p.member))))


def source_signature(*, guild_id, event_id, signup_source, profile_source,
                     capability_source, raids, revision):
    """Bind the existing signup signature to assignment inputs and scope.

    This is a freshness token, not authorization or a secret. Its caller must
    recompute under the existing transaction lock before publishing.
    Profile and capability digests must cover canonical, server-resolved
    content, including relevant lead-scope and verified talent changes.
    """
    _require(type(guild_id) is str and 0 < len(guild_id) <= 256
             and type(event_id) is str and 0 < len(event_id) <= 256,
             "scope")
    _require(all(_digest(s) for s in
                 (signup_source, profile_source, capability_source)), "source")
    _require(_integer(revision, 0, 2**63 - 1), "revision")
    raids = _layout(raids)
    config = [(r.number, r.capacity, sorted(r.limits), r.lead)
              for r in sorted(raids, key=lambda r: r.number)]
    value = ["raid-assignment-v1", guild_id, event_id, revision, signup_source,
             profile_source, capability_source, config]
    return sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=False)
                  .encode("utf-8")).hexdigest()
