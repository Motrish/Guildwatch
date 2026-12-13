"""Disposable negative CI probe for issue #102. Never merge this file."""
import unittest


class BranchProtectionNegativeProbe(unittest.TestCase):
    def test_intentional_failure(self):
        self.fail('Intentional QA failure: issue #102; DO NOT MERGE')
