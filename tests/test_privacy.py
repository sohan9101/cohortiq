"""Unit tests for HMAC-SHA256 pseudonymization and privacy guards."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cohortiq.etl.privacy import Pseudonymizer, assert_privacy_safe_report


class TestPrivacy(unittest.TestCase):
    def test_stable_pseudonyms_and_domain_separation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "hmac.key"
            p_run1 = Pseudonymizer.from_env_or_file(key_path=key_path)
            p_run2 = Pseudonymizer.from_env_or_file(key_path=key_path)

            raw_id = "12345678-1234-1234-1234-1234567890ab"
            tok1 = p_run1.pseudonymize(raw_id, domain="patient")
            tok2 = p_run2.pseudonymize(raw_id, domain="patient")
            tok_enc = p_run1.pseudonymize(raw_id, domain="encounter")

            self.assertEqual(tok1, tok2)
            self.assertNotEqual(tok1, tok_enc)
            self.assertTrue(tok1.startswith("pt_"))
            self.assertNotIn(raw_id, tok1)

    def test_report_privacy_guard_blocks_leaks(self) -> None:
        with self.assertRaises(RuntimeError):
            assert_privacy_safe_report("leak: 11111111-1111-1111-1111-111111111111")
        with self.assertRaises(RuntimeError):
            assert_privacy_safe_report("ssn: 123-45-6789")
        with self.assertRaises(RuntimeError):
            assert_privacy_safe_report("tok: pt_" + "a" * 64)
        # Safe aggregate text passes
        assert_privacy_safe_report("accepted_rows=100, rejected_rows=2, duplicates=1")


if __name__ == "__main__":
    unittest.main()
