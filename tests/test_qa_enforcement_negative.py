"""Disposable CI enforcement probe. Never merge this branch."""
import unittest

class BranchProtectionNegativeProbe(unittest.TestCase):
    def test_intentional_failure(self):
        self.fail("Intentional non-production branch-protection probe #102")
