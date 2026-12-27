"""Unit tests for medication terminology and laboratory unit normalization."""

from __future__ import annotations

import unittest

from cohortiq.etl.normalization import MedicationNormalizer, ObservationNormalizer


class TestNormalization(unittest.TestCase):
    def test_metformin_rxnorm_and_combination_fallback(self) -> None:
        norm = MedicationNormalizer()
        r1 = norm.normalize("860975", "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet")
        self.assertEqual(r1.generic_name, "metformin")
        self.assertEqual(r1.is_metformin, 1)
        self.assertEqual(r1.is_combination_product, 0)
        self.assertEqual(r1.mapping_status, "mapped")

        # Alternative dataset combination product containing metformin
        r2 = norm.normalize("999999", "Sitagliptin 50 MG / METFORMIN hydrochloride 500 MG Oral Tablet")
        self.assertEqual(r2.is_metformin, 1)
        self.assertEqual(r2.is_combination_product, 1)
        self.assertEqual(r2.mapping_status, "ingredient_match")

        # Unmapped medication audited explicitly rather than guessed
        r3 = norm.normalize("757594", "Jolivette 28 Day Pack")
        self.assertIsNone(r3.generic_name)
        self.assertEqual(r3.is_metformin, 0)
        self.assertEqual(r3.mapping_status, "unmapped")

        cov = norm.coverage_summary()
        self.assertEqual(cov["metformin_rows"], 2)
        self.assertEqual(cov["metformin_combination_rows"], 1)
        self.assertEqual(cov["unmapped_rows"], 1)

    def test_globulin_conversion_exact(self) -> None:
        norm = ObservationNormalizer()
        res = norm.normalize("10834-0", "2.3", "g/dL", "numeric")
        self.assertTrue(res.accepted)
        self.assertEqual(res.unit_standardized, "g/L")
        self.assertEqual(res.value_numeric, 23.0)
        self.assertEqual(res.was_unit_converted, 1)

    def test_enzyme_unit_normalization(self) -> None:
        norm = ObservationNormalizer()
        for code in ("6768-6", "1742-6", "1920-8"):
            res = norm.normalize(code, "42.5", "[iU]/L", "numeric")
            self.assertTrue(res.accepted)
            self.assertEqual(res.unit_standardized, "U/L")
            self.assertEqual(res.value_numeric, 42.5)
            self.assertEqual(res.was_unit_converted, 1)

    def test_egfr_incompatible_unit_quarantined(self) -> None:
        norm = ObservationNormalizer()
        bad = norm.normalize("33914-3", "78", "mL/min", "numeric")
        self.assertFalse(bad.accepted)
        self.assertEqual(bad.reject_reason, "INCOMPATIBLE_UNIT_EGFR_ML_MIN")

        good = norm.normalize("33914-3", "78", "mL/min/{1.73_m2}", "numeric")
        self.assertTrue(good.accepted)
        self.assertEqual(good.unit_standardized, "mL/min/{1.73_m2}")

    def test_hba1c_rules_and_low_values_preserved(self) -> None:
        norm = ObservationNormalizer()
        for val in ("2.3", "2.4"):
            res = norm.normalize("4548-4", val, "%", "numeric")
            self.assertTrue(res.accepted)
            self.assertEqual(res.value_numeric, float(val))
            self.assertEqual(res.clinical_range_flag, "below_typical_clinical_range")

        for bad_unit in ("", "null", "mmol/mol", "g/dL"):
            res = norm.normalize("4548-4", "6.2", bad_unit, "numeric")
            self.assertFalse(res.accepted)
            self.assertEqual(res.reject_reason, "INVALID_HBA1C_UNIT")

        non_finite = norm.normalize("4548-4", "NaN", "%", "numeric")
        self.assertFalse(non_finite.accepted)
        self.assertEqual(non_finite.reject_reason, "NON_FINITE_VALUE")

    def test_text_sentinel_null_and_redaction(self) -> None:
        norm = ObservationNormalizer()
        # Safe allowlisted smoking category preserved
        safe = norm.normalize("72166-2", "Never smoker", "", "text")
        self.assertTrue(safe.accepted)
        self.assertEqual(safe.value_text, "Never smoker")
        self.assertEqual(safe.is_value_redacted, 0)

        # Free-text / sensitive cause of death with literal 'null' unit redacted & normalized
        red = norm.normalize("69453-9", "Acute myocardial infarction (free text)", "null", "text")
        self.assertTrue(red.accepted)
        self.assertIsNone(red.value_text)
        self.assertEqual(red.is_value_redacted, 1)
        self.assertIsNone(red.unit_raw)
        self.assertEqual(red.was_unit_sentinel, 1)


if __name__ == "__main__":
    unittest.main()
