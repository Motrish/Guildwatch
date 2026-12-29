"""Inactive canonical profile and task validation for the assignment service.

The caller supplies server-resolved layout, previous locks, and eligibility.
This module is not a permission resolver or a runtime publication path.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from raid_assignment_contract import (
    Placement, RaidLimit, _key, _integer, _require,
)

KINDS = frozenset(("buff", "debuff", "totem", "kick", "dispel", "heal", "tank"))
_KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_TARGET = re.compile(r"[a-z0-9][a-z0-9_:.()-]{0,127}")


def _token(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


@dataclass(frozen=True)
class Requirement:
    key: str
    kind: str
    target: str
    primary: int
    backup: int = 0

    def __post_init__(self):
        _require(_token(self.key, _KEY), "requirement_key")
        _require(type(self.kind) is str and self.kind in KINDS, "task_kind")
        _require(_token(self.target, _TARGET), "task_target")
        _require(_integer(self.primary, 1, 40) and _integer(self.backup, 0, 40),
                 "task_demand")


@dataclass(frozen=True)
class Profile:
    guild: str
    key: str
    revision: int
    requirements: tuple[Requirement, ...]

    def __post_init__(self):
        _require(type(self.guild) is str and 0 < len(self.guild) <= 256
                 and self.guild.isprintable(), "profile_scope")
        _require(_token(self.key, _KEY), "profile_key")
        _require(_integer(self.revision, 1, 2**63 - 1), "profile_revision")
        _require(type(self.requirements) is tuple
                 and all(type(r) is Requirement for r in self.requirements),
                 "profile_requirements")
        _require(len({r.key for r in self.requirements}) == len(self.requirements),
                 "duplicate_requirement")

    @property
    def digest(self):
        rows = [(r.key, r.kind, r.target, r.primary, r.backup)
                for r in sorted(self.requirements, key=lambda r: r.key)]
        body = ["raid-profile-v1", self.guild, self.key, self.revision, rows]
        return sha256(json.dumps(body, separators=(",", ":"), ensure_ascii=False)
                      .encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Task:
    raid: int
    requirement: Requirement
    locked: bool = False

    def __post_init__(self):
        _require(_integer(self.raid, 1, 2), "task_raid")
        _require(type(self.requirement) is Requirement, "task_requirement")
        _require(type(self.locked) is bool, "task_lock")

    @property
    def identity(self):
        return self.raid, self.requirement.key


@dataclass(frozen=True)
class TaskMember:
    raid: int
    task: str
    role: str
    ordinal: int
    member: int | str
    position: int
    locked: bool = False

    def __post_init__(self):
        _require(_integer(self.raid, 1, 2) and _token(self.task, _KEY), "task_identity")
        _require(type(self.role) is str and self.role in ("primary", "backup"),
                 "assignment_role")
        _require(_integer(self.ordinal, 1, 40), "task_ordinal")
        _require(_key(self.member), "member_identity")
        _require(_integer(self.position, 1, 40), "task_position")
        _require(type(self.locked) is bool, "task_member_lock")

    @property
    def identity(self):
        return self.raid, self.task, self.role, self.ordinal


def validate_tasks(profile, raids, placements, tasks, members, *,
                   eligible=(), previous_tasks=(), previous_members=()):
    """Validate structural integrity and demands against a validated whole layout.

    Each eligible triple (raid, task key, member) must be generated from
    confirmed server-side evidence, not from a submitted payload. Missing
    eligibility fails closed. Specific ability/target/stacking and completeness
    policy is external; this function reports unmet demand rather than
    silently implying coverage. Profile requirements are mandatory per raid.
    Prior locks must come from the authoritative draft under the write lock.
    """
    _require(type(profile) is Profile, "profile")
    raids = tuple(raids)
    _require(len(raids) in (1, 2) and all(type(r) is RaidLimit for r in raids)
             and {r.number for r in raids} == set(range(1, len(raids)+1)), "raid_count")
    capacities = {r.number: r.capacity for r in raids}
    placements = tuple(placements)
    _require(all(type(p) is Placement for p in placements), "placements")
    seats = {p.member: (p.raid, p.slot) for p in placements}
    _require(len(seats) == len(placements), "duplicate_member")
    active = [(p.raid, p.slot) for p in placements if p.raid]
    _require(len(active) == len(set(active)), "duplicate_slot")
    _require(all(raid in capacities and slot <= capacities[raid]
                 for raid, slot in active), "raid_capacity")
    tasks = tuple(tasks)
    _require(all(type(t) is Task and t.raid in capacities for t in tasks), "task")
    by_task = {t.identity: t for t in tasks}
    _require(len(by_task) == len(tasks), "duplicate_task")
    for raid in capacities:
        for req in profile.requirements:
            t = by_task.get((raid, req.key))
            _require(t is not None and t.requirement == req, "profile_task_missing_or_changed")
    eligible = tuple(eligible)
    _require(all(type(e) is tuple and len(e) == 3 and _integer(e[0], 1, 2)
                 and _token(e[1], _KEY) and _key(e[2]) for e in eligible),
             "task_eligibility")
    allowed = frozenset(eligible)
    members = tuple(members)
    _require(all(type(m) is TaskMember for m in members), "task_members")
    by_member = {m.identity: m for m in members}
    _require(len(by_member) == len(members), "duplicate_task_ordinal")
    used = set()
    counts = {}
    for m in members:
        task = by_task.get((m.raid, m.task))
        _require(task is not None, "unknown_task")
        _require(seats.get(m.member) == (m.raid, m.position), "task_seat")
        key = (m.raid, m.task, m.member)
        _require(key not in used, "duplicate_task_member")
        used.add(key)
        _require(key in allowed, "task_unconfirmed")
        limit = task.requirement.primary if m.role == "primary" else task.requirement.backup
        _require(m.ordinal <= limit, "task_demand_exceeded")
        count_key = (m.raid, m.task, m.role)
        counts[count_key] = counts.get(count_key, 0) + 1
    previous_tasks, previous_members = tuple(previous_tasks), tuple(previous_members)
    for old in previous_tasks:
        _require(type(old) is Task, "previous_task")
        if old.locked:
            _require(by_task.get(old.identity) == old, "locked_task")
            old_members = {m for m in previous_members if type(m) is TaskMember
                           and (m.raid, m.task) == old.identity}
            new_members = {m for m in members if (m.raid, m.task) == old.identity}
            _require(old_members == new_members, "locked_task_members")
    for old in previous_members:
        _require(type(old) is TaskMember, "previous_task_member")
        if old.locked:
            _require(by_member.get(old.identity) == old, "locked_task_member")
    deficits = tuple((t.raid, t.requirement.key, role, count - counts.get(
        (t.raid, t.requirement.key, role), 0))
        for t in sorted(tasks, key=lambda t: t.identity)
        for role, count in (("primary", t.requirement.primary), ("backup", t.requirement.backup))
        if count > counts.get((t.raid, t.requirement.key, role), 0))
    return deficits
