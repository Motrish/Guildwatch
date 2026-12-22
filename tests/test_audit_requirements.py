from datetime import date
import unittest
from scripts.audit_requirements import audit_args, CVE


class AuditRequirementsTests(unittest.TestCase):
    def test_only_exact_pin_before_expiry_is_exempt(self):
        args = audit_args("Flask==3.1.3\nPillow==13.0.0\n", date(2027, 1, 2))
        self.assertIn("--strict", args)
        self.assertEqual(args[-2:], ["--ignore-vuln", CVE])
        self.assertEqual(args.count("--ignore-vuln"), 1)

    def test_expired_or_changed_pin_is_strict_without_exceptions(self):
        for req, today in [
            ("Pillow==13.0.0\n", date(2027, 1, 3)),
            ("Pillow==13.0.0\n", date(2027, 1, 4)),
            ("Pillow==13.1.0\n", date(2026, 12, 22)),
            ("Pillow>=13.0.0\n", date(2026, 12, 22)),
            ("Pillow==13.0.0\nPillow==13.0.0\n", date(2026, 12, 22)),
            ("Flask==3.1.3\n", date(2026, 12, 22)),
        ]:
            with self.subTest(req=req, today=today):
                args = audit_args(req, today)
                self.assertIn("--strict", args)
                self.assertNotIn("--ignore-vuln", args)
