"""Pure profile and task integrity regression tests."""
import unittest
from dataclasses import replace
from raid_assignment_contract import InvalidAssignment, Placement, RaidLimit
from raid_assignment_tasks import Profile, Requirement, Task, TaskMember, validate_tasks


class RaidAssignmentTaskTests(unittest.TestCase):
    def setUp(self):
        self.req = Requirement("kick", "kick", "enemy", 1, 1)
        self.profile = Profile("g", "standard", 1, (self.req,))
        self.raids = (RaidLimit(1, 2, lead=1), RaidLimit(2, 2, lead=3))
        self.guest = "guest-" + "a" * 64
        self.seats = (Placement(1, 1, 1), Placement(self.guest, 1, 2),
                      Placement(3, 2, 1), Placement(4, 0, 0))
        self.tasks = (Task(1, self.req), Task(2, self.req))
        self.members = (TaskMember(1, "kick", "primary", 1, 1, 1),
                        TaskMember(1, "kick", "backup", 1, self.guest, 2),
                        TaskMember(2, "kick", "primary", 1, 3, 1))
        self.eligible = ((1, "kick", 1), (1, "kick", self.guest), (2, "kick", 3))

    def check(self, **kw):
        args = dict(profile=self.profile, raids=self.raids, placements=self.seats,
                    tasks=self.tasks, members=self.members, eligible=self.eligible)
        return validate_tasks(**dict(args, **kw))

    def reject(self, code, **kw):
        with self.assertRaisesRegex(InvalidAssignment, "^" + code + "$"):
            self.check(**kw)

    def test_digest_canonical_and_sensitive(self):
        other = Requirement("heal", "heal", "tank", 2)
        p = replace(self.profile, requirements=(self.req, other))
        self.assertEqual(p.digest, replace(p, requirements=(other, self.req)).digest)
        for changed in (replace(p, guild="other"), replace(p, revision=2),
                        replace(p, key="other"), replace(p, requirements=(self.req,)),
                        replace(p, requirements=(replace(self.req, backup=0), other))):
            self.assertNotEqual(p.digest, changed.digest)
        with self.assertRaises(InvalidAssignment):
            replace(p, requirements=(self.req, self.req))

    def test_missing_demand_and_canonical_result(self):
        self.assertEqual(self.check(), ((2, "kick", "backup", 1),))
        self.assertEqual(self.check(tasks=self.tasks[::-1], members=self.members[::-1]),
                         self.check())
        self.reject("profile_task_missing_or_changed", tasks=self.tasks[:1])
        self.reject("profile_task_missing_or_changed",
                    tasks=(self.tasks[0], Task(2, replace(self.req, backup=0))))

    def test_unconfirmed_reserve_cross_raid_and_stale_seat_rejected(self):
        self.reject("task_unconfirmed", eligible=())
        for member in (replace(self.members[0], member=3),
                       replace(self.members[0], member=4),
                       replace(self.members[0], position=2)):
            self.reject("task_seat", members=(member, *self.members[1:]))

    def test_duplicate_and_overdemand(self):
        self.reject("duplicate_task_ordinal", members=self.members + self.members[:1])
        self.reject("duplicate_task_member", members=(self.members[0],
                    replace(self.members[1], member=1, position=1), self.members[2]))
        self.reject("task_demand_exceeded",
                    members=(replace(self.members[0], ordinal=2), *self.members[1:]))

    def test_task_and_member_locks(self):
        task = replace(self.tasks[0], locked=True)
        self.reject("locked_task", previous_tasks=(task,))
        self.reject("locked_task_members", tasks=(task, self.tasks[1]),
                    members=self.members[1:], previous_tasks=(task,),
                    previous_members=iter(self.members))
        member = replace(self.members[0], locked=True)
        self.reject("locked_task_member", previous_members=(member,))
        self.assertEqual(self.check(members=(member,*self.members[1:]),
                                    previous_members=(member,)), self.check())

    def test_types_and_machine_keys(self):
        for args in (("bad key", "kick", "enemy", 1, 0),
                     ("key", "invalid", "enemy", 1, 0),
                     ("key", "kick", "Enemy", 1, 0),
                     ("key", "kick", "enemy", True, 0)):
            with self.assertRaises(InvalidAssignment):
                Requirement(*args)
        with self.assertRaises(InvalidAssignment):
            replace(self.members[0], locked=1)
        self.reject("task_eligibility", eligible=((True, "kick", 1),))


if __name__ == "__main__":
    unittest.main()
