"""Validation and SQL-injection safety tests for CohortQuerySpec and query builder."""

from __future__ import annotations

import unittest

from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.query_builder import build_cohort_count_sql, build_cohort_explanation


class TestQueryBuilder(unittest.TestCase):
    def test_single_domain_queries_compile_parameterized(self) -> None:
        diag = CohortQuerySpec(diagnosis_code="44054006")
        sql_d, params_d = build_cohort_count_sql(diag)
        self.assertIn("WHERE c.code = ?", sql_d)
        self.assertEqual(params_d, ("44054006",))

        med = CohortQuerySpec(medication_ingredient="metformin")
        sql_m, params_m = build_cohort_count_sql(med)
        self.assertIn("m.is_metformin = 1", sql_m)
        self.assertEqual(params_m, ())

        lab = CohortQuerySpec(lab_code="4548-4", lab_unit="%", lab_operator=">", lab_threshold=6.5)
        sql_l, params_l = build_cohort_count_sql(lab)
        self.assertIn("o.value_numeric > ?", sql_l)
        self.assertEqual(params_l, ("4548-4", "%", 6.5))

    def test_invalid_operator_rejected(self) -> None:
        for bad_op in ("!=", "<>", "LIKE", "> 0 OR 1=1", ""):
            with self.assertRaises(QueryValidationError):
                CohortQuerySpec(
                    lab_code="4548-4", lab_unit="%", lab_operator=bad_op, lab_threshold=5.7
                )

    def test_sql_injection_attempts_rejected(self) -> None:
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(diagnosis_code="44054006' OR '1'='1")
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(medication_ingredient="metformin; DROP TABLE patients;--")
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(lab_code="4548-4 UNION SELECT patient_key FROM patients")
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(lab_code="4548-4", lab_unit="%' OR 1=1 --")

    def test_individual_targeting_filters_rejected(self) -> None:
        for bad_key in ("patient_id", "patient_key", "name", "birth_date", "ssn", "address", "sql", "where"):
            with self.assertRaises(QueryValidationError):
                CohortQuerySpec.from_dict({"diagnosis_code": "44054006", bad_key: "x"})

    def test_incompatible_combinations_rejected(self) -> None:
        # Empty query
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec()
        # Age filter without medication criterion
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(diagnosis_code="44054006", min_age_at_med_start=18)
        # Temporal filter without medication criterion
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(lab_code="4548-4", temporal_relation="after")
        # min_age > max_age
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(medication_ingredient="metformin", min_age_at_med_start=50, max_age_at_med_start=30)
        # Operator without threshold
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(lab_code="4548-4", lab_operator=">")
        # Non-finite threshold
        with self.assertRaises(QueryValidationError):
            CohortQuerySpec(lab_code="4548-4", lab_operator=">", lab_threshold=float("nan"))

    def test_explanation_omits_unsafe_funnel_counts(self) -> None:
        spec = CohortQuerySpec(
            diagnosis_code="44054006",
            medication_ingredient="metformin",
            min_age_at_med_start=18,
            lab_code="4548-4",
            lab_unit="%",
            lab_operator=">",
            lab_threshold=5.7,
            temporal_relation="after",
        )
        exp = build_cohort_explanation(spec)
        self.assertIn("44054006", exp["summary"])
        self.assertIn("March 1 leap-day policy", exp["summary"])
        self.assertEqual(exp["counting_method"], "distinct_patients_via_exists")

    def test_explanation_does_not_echo_unrecognized_custom_strings(self) -> None:
        custom = CohortQuerySpec(
            diagnosis_code="CUSTOM_ID_9991",
            medication_ingredient="ALICE_SECRET_DRUG",
            lab_code="LAB_TOKEN_77",
            lab_unit="customUnit",
            lab_operator=">",
            lab_threshold=5.0,
            temporal_relation="any",
        )
        exp = build_cohort_explanation(custom)
        joined = str(exp)
        for secret in ("CUSTOM_ID_9991", "ALICE_SECRET_DRUG", "LAB_TOKEN_77", "customUnit"):
            self.assertNotIn(secret, joined)
        self.assertIn("specified diagnosis code", exp["summary"])
        self.assertIn("specified generic ingredient", exp["summary"])
        self.assertIn("specified observation code", exp["summary"])
        self.assertIn("specified standardized unit", exp["summary"])


if __name__ == "__main__":
    unittest.main()
