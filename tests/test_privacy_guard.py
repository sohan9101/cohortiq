"""Privacy guard and regression tests for CohortIQ Phase 2."""

from __future__ import annotations

import os
import unittest

from cohortiq.research.privacy_guard import (
    SUPPRESSED_MESSAGE,
    apply_cohort_threshold,
    assert_safe_research_output,
    build_safe_result,
    safe_error_message,
)


class TestPrivacyGuard(unittest.TestCase):
    def test_counts_below_10_return_identical_suppressed_response(self) -> None:
        expected = {
            "status": "suppressed",
            "count": None,
            "message": SUPPRESSED_MESSAGE,
        }
        for n in (0, 1, 2, 5, 9):
            self.assertEqual(apply_cohort_threshold(n), expected)

        # Boundary: 10 is released
        self.assertEqual(
            apply_cohort_threshold(10),
            {"status": "released", "count": 10, "message": None},
        )

    def test_no_suppressed_count_leakage_in_payload(self) -> None:
        r0 = build_safe_result(
            query_name="q", raw_count=0, explanation={"summary": "ok"}, elapsed_ms=1.2
        )
        r9 = build_safe_result(
            query_name="q", raw_count=9, explanation={"summary": "ok"}, elapsed_ms=1.2
        )
        self.assertEqual(r0, r9)
        self.assertIsNone(r0["count"])
        self.assertNotIn("0", r0["message"])
        self.assertNotIn("9", r9["message"])

    def test_blocks_non_uuid_identifiers_secrets_and_pii_fields(self) -> None:
        # UUID
        with self.assertRaises(RuntimeError):
            assert_safe_research_output({"text": "11111111-1111-1111-1111-111111111111"})
        # SSN
        with self.assertRaises(RuntimeError):
            assert_safe_research_output({"text": "123-45-6789"})
        # Pseudonym token
        with self.assertRaises(RuntimeError):
            assert_safe_research_output({"text": "pt_" + "a" * 64})
        # Restricted field label
        with self.assertRaises(RuntimeError):
            assert_safe_research_output({"birth_date": "1980-01-01"})
        # Non-UUID custom identifying string passed as forbidden token
        with self.assertRaises(RuntimeError):
            assert_safe_research_output(
                {"text": "raw value leaked: PT-ALPHA-00918"},
                forbidden_tokens=("PT-ALPHA-00918",),
            )
        # Environment secret key leak
        old = os.environ.get("COHORTIQ_HMAC_KEY")
        os.environ["COHORTIQ_HMAC_KEY"] = "deadbeefcafebabe0123456789"
        try:
            with self.assertRaises(RuntimeError):
                assert_safe_research_output({"leak": "deadbeefcafebabe0123456789"})
        finally:
            if old is None:
                os.environ.pop("COHORTIQ_HMAC_KEY", None)
            else:
                os.environ["COHORTIQ_HMAC_KEY"] = old

    def test_safe_error_message_generic(self) -> None:
        msg = safe_error_message()
        self.assertNotIn("SELECT", msg.upper())
        self.assertNotIn("SQLITE", msg.upper())


if __name__ == "__main__":
    unittest.main()
