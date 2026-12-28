"""Prevent fixture inheritance from silently multiplying portal regressions."""
import unittest

import test_portal


class PortalDiscoveryTests(unittest.TestCase):
    def test_portal_fixture_has_no_tests_and_each_case_owns_its_methods(self):
        fixture = test_portal.PortalFixture
        self.assertFalse(issubclass(fixture, unittest.TestCase))
        loader = unittest.TestLoader()
        self.assertEqual(loader.getTestCaseNames(fixture), [])
        seen = set()
        for case in (test_portal.PortalTest, test_portal.SecurityRegressionTests,
                     test_portal.CharacterProfileTests):
            with self.subTest(case=case.__name__):
                self.assertTrue(issubclass(case, fixture))
                self.assertTrue(issubclass(case, unittest.TestCase))
                self.assertIs(case.setUp, fixture.setUp)
                owned = {name for name, value in vars(case).items()
                         if name.startswith("test_") and callable(value)}
                discovered = set(loader.getTestCaseNames(case))
                self.assertTrue(owned)
                self.assertEqual(discovered, owned)
                self.assertFalse(seen & discovered)
                seen.update(discovered)
