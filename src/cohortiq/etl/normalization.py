"""Medication terminology and laboratory unit normalization rules for CohortIQ.

Design principles:
- RxNorm code 860975 maps to generic name `metformin`.
- Alternative datasets with additional metformin-containing single-agent or
  combination products are matched via controlled case-insensitive ingredient
  matching (`\\bmetformin\\b`), never by hardcoded patient counts.
- Only verified RxNorm -> generic mappings are included in `MEDICATION_CODE_MAP`;
  brand-only or unverified products stay `unmapped` and are explicitly audited.
- Laboratory unit conversions use exact `Decimal` arithmetic. Clinically
  incompatible units (e.g., eGFR `mL/min` vs `mL/min/{1.73_m2}`) are quarantined.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from cohortiq.etl.privacy import filter_text_observation_value
from cohortiq.etl.validation import parse_finite_decimal

# Controlled case-insensitive ingredient pattern for metformin detection.
METFORMIN_INGREDIENT_RE = re.compile(r"\bmetformin\b", re.IGNORECASE)

# Sentinel strings treated as missing units (converted to SQL NULL and audited).
UNIT_NULL_SENTINELS: frozenset[str] = frozenset({"", "null", "none", "na", "n/a", "nan"})

# Verified RxNorm -> (generic_name, is_combination_product) mapping derived from
# explicit generic ingredient names observed in the CohortIQ medication vocabulary.
# Brand-only contraceptive packs and unverified entries are intentionally omitted so
# unmapped terminology coverage is reported honestly rather than guessed.
MEDICATION_CODE_MAP: dict[str, tuple[str, bool]] = {
    # Glucose-lowering agents
    "860975": ("metformin", False),
    "106892": ("insulin human isophane / regular insulin human", True),
    "865098": ("insulin lispro", False),
    "897122": ("liraglutide", False),
    "1373463": ("canagliflozin", False),
    # Cardiovascular / lipid / anticoagulation
    "314076": ("lisinopril", False),
    "314077": ("lisinopril", False),
    "310798": ("hydrochlorothiazide", False),
    "308136": ("amlodipine", False),
    "197361": ("amlodipine", False),
    "205923": ("epoetin alfa", False),
    "314231": ("simvastatin", False),
    "312961": ("simvastatin", False),
    "259255": ("atorvastatin", False),
    "705129": ("nitroglycerin", False),
    "855332": ("warfarin", False),
    "197604": ("digoxin", False),
    "897718": ("verapamil", False),
    "309362": ("clopidogrel", False),
    "313988": ("furosemide", False),
    "1719286": ("furosemide", False),
    "200033": ("carvedilol", False),
    "979492": ("losartan", False),
    "1804799": ("alteplase", False),
    "1656354": ("sacubitril / valsartan", True),
    "833036": ("captopril", False),
    "243670": ("aspirin", False),
    "834357": ("amiodarone", False),
    # Respiratory / allergy
    "895994": ("fluticasone propionate", False),
    "2123111": ("albuterol", False),
    "896209": ("fluticasone propionate / salmeterol", True),
    "477045": ("chlorpheniramine", False),
    "1363309": ("chlorpheniramine", False),
    "665078": ("loratadine", False),
    "311372": ("loratadine", False),
    "997488": ("fexofenadine", False),
    "997501": ("fexofenadine", False),
    "1049630": ("diphenhydramine", False),
    "1014678": ("cetirizine", False),
    "1014676": ("cetirizine", False),
    "197378": ("astemizole", False),
    "141918": ("terfenadine", False),
    # Analgesics / anti-inflammatory / steroids
    "313782": ("acetaminophen", False),
    "313820": ("acetaminophen", False),
    "849574": ("naproxen", False),
    "198014": ("naproxen", False),
    "310965": ("ibuprofen", False),
    "198405": ("ibuprofen", False),
    "1049221": ("acetaminophen / oxycodone", True),
    "1049635": ("acetaminophen / oxycodone", True),
    "856987": ("acetaminophen / hydrocodone", True),
    "857005": ("acetaminophen / hydrocodone", True),
    "856980": ("acetaminophen / hydrocodone", True),
    "1860154": ("oxycodone", False),
    "861467": ("meperidine", False),
    "1732136": ("morphine", False),
    "1735006": ("fentanyl", False),
    "1723208": ("alfentanil", False),
    "1809104": ("sufentanil", False),
    "1729584": ("remifentanil", False),
    "312617": ("prednisone", False),
    "312615": ("prednisone", False),
    "106258": ("hydrocortisone", False),
    "197541": ("colchicine", False),
    # Anti-infectives
    "562251": ("amoxicillin / clavulanate", True),
    "308192": ("amoxicillin", False),
    "308182": ("amoxicillin", False),
    "834102": ("penicillin v", False),
    "834061": ("penicillin v", False),
    "105078": ("penicillin g", False),
    "311989": ("nitrofurantoin", False),
    "311995": ("nitrofurantoin", False),
    "309097": ("cefuroxime", False),
    "309043": ("cefaclor", False),
    "309045": ("cefaclor", False),
    "1650142": ("doxycycline", False),
    "1652673": ("doxycycline", False),
    "1659149": ("piperacillin / tazobactam", True),
    "789980": ("ampicillin", False),
    "1665227": ("ciprofloxacin", False),
    # Oncology / endocrine / bone
    "1736854": ("cisplatin", False),
    "583214": ("paclitaxel", False),
    "1734340": ("etoposide", False),
    "1860480": ("docetaxel", False),
    "752899": ("leuprolide", False),
    "1803932": ("leucovorin", False),
    "1736776": ("oxaliplatin", False),
    "1732186": ("epirubicin", False),
    "1734919": ("cyclophosphamide", False),
    "1790099": ("doxorubicin", False),
    "198240": ("tamoxifen", False),
    "105585": ("methotrexate", False),
    "727762": ("fulvestrant", False),
    "1873983": ("ribociclib", False),
    "310261": ("exemestane", False),
    "1601380": ("palbociclib", False),
    "200064": ("letrozole", False),
    "1940648": ("neratinib", False),
    "904419": ("alendronic acid", False),
    "1114085": ("zoledronic acid", False),
    "966222": ("levothyroxine", False),
    "1000126": ("medroxyprogesterone", False),
    "389221": ("etonogestrel", False),
    "1366343": ("levonorgestrel", False),
    # Neuro / psych / anesthesia / supportive
    "310436": ("galantamine", False),
    "996740": ("memantine", False),
    "1100184": ("donepezil", False),
    "997223": ("donepezil", False),
    "1599803": ("donepezil / memantine", True),
    "313185": ("tacrine", False),
    "308971": ("carbamazepine", False),
    "197591": ("diazepam", False),
    "309845": ("diazepam", False),
    "312938": ("sertraline", False),
    "204892": ("clonazepam", False),
    "310385": ("fluoxetine", False),
    "483438": ("pregabalin", False),
    "596926": ("duloxetine", False),
    "833135": ("milnacipran", False),
    "1740467": ("ondansetron", False),
    "241834": ("cyclosporine", False),
    "313002": ("sodium chloride", False),
    "1808217": ("propofol", False),
    "1234995": ("rocuronium", False),
    "311700": ("midazolam", False),
    "542347": ("isoflurane", False),
    "562366": ("desflurane", False),
    "608139": ("atomoxetine", False),
    "1091392": ("methylphenidate", False),
    "1870230": ("epinephrine", False),
    "1660014": ("epinephrine", False),
    "1190795": ("atropine", False),
    "310325": ("ferrous sulfate", False),
    "1094107": ("phenazopyridine", False),
    "197319": ("allopurinol", False),
}


@dataclass(frozen=True)
class MedicationNormalizationResult:
    generic_name: str | None
    is_metformin: int
    is_combination_product: int
    mapping_status: str  # 'mapped' | 'ingredient_match' | 'unmapped'


class MedicationNormalizer:
    """Reusable medication normalizer with terminology coverage tracking."""

    def __init__(self, code_map: dict[str, tuple[str, bool]] | None = None) -> None:
        self._code_map = code_map if code_map is not None else MEDICATION_CODE_MAP
        self.mapped_rows = 0
        self.ingredient_match_rows = 0
        self.unmapped_rows = 0
        self.metformin_rows = 0
        self.metformin_combo_rows = 0
        self.mapped_codes: set[str] = set()
        self.ingredient_match_codes: set[str] = set()
        self.unmapped_code_counts: Counter[tuple[str, str]] = Counter()
        self.metformin_code_counts: Counter[tuple[str, str]] = Counter()

    def normalize(self, code: str, description: str) -> MedicationNormalizationResult:
        c_trim = code.strip()
        d_trim = description.strip()
        mapped = self._code_map.get(c_trim)
        has_metformin_kw = METFORMIN_INGREDIENT_RE.search(d_trim) is not None

        if mapped is not None:
            generic_name, is_combo = mapped
            is_met = 1 if ("metformin" in generic_name.lower() or has_metformin_kw) else 0
            if is_met and "/" in d_trim and not is_combo:
                is_combo = True
            self.mapped_rows += 1
            self.mapped_codes.add(c_trim)
            if is_met:
                self.metformin_rows += 1
                self.metformin_combo_rows += int(is_combo)
                self.metformin_code_counts[(c_trim, d_trim)] += 1
            return MedicationNormalizationResult(
                generic_name=generic_name,
                is_metformin=is_met,
                is_combination_product=int(is_combo),
                mapping_status="mapped",
            )

        # Controlled ingredient-level fallback for alternative metformin products.
        if has_metformin_kw:
            is_combo = 1 if "/" in d_trim else 0
            self.ingredient_match_rows += 1
            self.ingredient_match_codes.add(c_trim)
            self.metformin_rows += 1
            self.metformin_combo_rows += is_combo
            self.metformin_code_counts[(c_trim, d_trim)] += 1
            return MedicationNormalizationResult(
                generic_name="metformin combination" if is_combo else "metformin",
                is_metformin=1,
                is_combination_product=is_combo,
                mapping_status="ingredient_match",
            )

        self.unmapped_rows += 1
        self.unmapped_code_counts[(c_trim, d_trim)] += 1
        return MedicationNormalizationResult(
            generic_name=None,
            is_metformin=0,
            is_combination_product=1 if "/" in d_trim else 0,
            mapping_status="unmapped",
        )

    def coverage_summary(self) -> dict[str, object]:
        total_rows = self.mapped_rows + self.ingredient_match_rows + self.unmapped_rows
        distinct_mapped = len(self.mapped_codes) + len(self.ingredient_match_codes)
        distinct_unmapped = len({c for c, _ in self.unmapped_code_counts})
        distinct_total = distinct_mapped + distinct_unmapped
        return {
            "total_rows": total_rows,
            "mapped_rows": self.mapped_rows,
            "ingredient_match_rows": self.ingredient_match_rows,
            "unmapped_rows": self.unmapped_rows,
            "row_coverage_pct": round(
                ((self.mapped_rows + self.ingredient_match_rows) / total_rows) * 100.0, 2
            )
            if total_rows
            else 0.0,
            "distinct_mapped_codes": distinct_mapped,
            "distinct_unmapped_codes": distinct_unmapped,
            "code_coverage_pct": round((distinct_mapped / distinct_total) * 100.0, 2)
            if distinct_total
            else 0.0,
            "metformin_rows": self.metformin_rows,
            "metformin_combination_rows": self.metformin_combo_rows,
            "metformin_codes": [
                {"code": c, "description": d, "row_count": cnt}
                for (c, d), cnt in self.metformin_code_counts.most_common()
            ],
            "unmapped_codes": [
                {"code": c, "description": d, "row_count": cnt}
                for (c, d), cnt in self.unmapped_code_counts.most_common()
            ],
        }


# Canonical LOINC laboratory unit specifications:
# code -> (canonical_unit, {accepted_alternate_unit: Decimal multiplier}, incompatible_units)
LAB_UNIT_SPECS: dict[str, tuple[str, dict[str, Decimal], frozenset[str]]] = {
    "4548-4": ("%", {}, frozenset()),
    "6768-6": ("U/L", {"[iU]/L": Decimal("1")}, frozenset()),
    "1742-6": ("U/L", {"[iU]/L": Decimal("1")}, frozenset()),
    "1920-8": ("U/L", {"[iU]/L": Decimal("1")}, frozenset()),
    "10834-0": ("g/L", {"g/dL": Decimal("10")}, frozenset()),
    "33914-3": ("mL/min/{1.73_m2}", {}, frozenset({"mL/min"})),
}


@dataclass(frozen=True)
class ObservationNormalizationResult:
    accepted: bool
    reject_reason: str | None
    reject_detail: str | None
    observation_type: str
    value_numeric: float | None
    value_text: str | None
    is_value_redacted: int
    unit_raw: str | None
    unit_standardized: str | None
    was_unit_converted: int
    was_unit_sentinel: int
    unit_status: str
    clinical_range_flag: str | None


class ObservationNormalizer:
    """Reusable lab/observation normalizer with conversion & anomaly auditing."""

    def __init__(self) -> None:
        self.unit_conversions: Counter[tuple[str, str, str]] = Counter()
        self.quarantined_units: Counter[tuple[str, str, str]] = Counter()
        self.sentinel_null_units: Counter[str] = Counter()
        self.redacted_text_codes: Counter[str] = Counter()
        self.observed_units_by_code: dict[str, Counter[str]] = defaultdict(Counter)
        self.hba1c_low_flag_count = 0
        self.hba1c_high_flag_count = 0

    def normalize(
        self,
        code: str,
        raw_value: str,
        raw_units: str,
        raw_type: str,
    ) -> ObservationNormalizationResult:
        obs_type = raw_type.strip().lower()
        if obs_type not in ("numeric", "text"):
            return ObservationNormalizationResult(
                accepted=False,
                reject_reason="INVALID_OBSERVATION_TYPE",
                reject_detail=f"type={obs_type or 'blank'}",
                observation_type=obs_type,
                value_numeric=None,
                value_text=None,
                is_value_redacted=0,
                unit_raw=None,
                unit_standardized=None,
                was_unit_converted=0,
                was_unit_sentinel=0,
                unit_status="observed_unmapped_unit",
                clinical_range_flag=None,
            )

        u_trimmed = raw_units.strip()
        is_literal_sentinel = u_trimmed != "" and u_trimmed.lower() in UNIT_NULL_SENTINELS
        is_blank_or_sentinel = u_trimmed == "" or is_literal_sentinel
        if is_literal_sentinel:
            self.sentinel_null_units[code] += 1
        unit_clean: str | None = None if is_blank_or_sentinel else u_trimmed

        if obs_type == "text":
            safe_val, was_redacted = filter_text_observation_value(code, raw_value)
            if was_redacted:
                self.redacted_text_codes[code] += 1
            if unit_clean is None:
                unit_status = "missing_allowed"
            else:
                unit_status = "canonical"
            return ObservationNormalizationResult(
                accepted=True,
                reject_reason=None,
                reject_detail=None,
                observation_type="text",
                value_numeric=None,
                value_text=safe_val,
                is_value_redacted=int(was_redacted),
                unit_raw=unit_clean,
                unit_standardized=unit_clean,
                was_unit_converted=0,
                was_unit_sentinel=int(is_literal_sentinel),
                unit_status=unit_status,
                clinical_range_flag=None,
            )

        # Numeric observation path
        dec_val, num_err = parse_finite_decimal(raw_value)
        if num_err is not None or dec_val is None:
            return ObservationNormalizationResult(
                accepted=False,
                reject_reason=num_err or "NON_NUMERIC_VALUE",
                reject_detail=f"code={code}",
                observation_type="numeric",
                value_numeric=None,
                value_text=None,
                is_value_redacted=0,
                unit_raw=unit_clean,
                unit_standardized=None,
                was_unit_converted=0,
                was_unit_sentinel=int(is_literal_sentinel),
                unit_status="observed_unmapped_unit",
                clinical_range_flag=None,
            )

        if unit_clean is not None:
            self.observed_units_by_code[code][unit_clean] += 1
        else:
            self.observed_units_by_code[code]["<NULL>"] += 1

        spec = LAB_UNIT_SPECS.get(code)
        was_converted = 0
        unit_status = "canonical"
        unit_std = unit_clean
        std_dec = dec_val

        if spec is not None:
            canonical_unit, conversions, incompatible = spec
            if unit_clean is None:
                reason = "INVALID_HBA1C_UNIT" if code == "4548-4" else "MISSING_REQUIRED_UNIT"
                self.quarantined_units[(code, "<NULL>", reason)] += 1
                return ObservationNormalizationResult(
                    accepted=False,
                    reject_reason=reason,
                    reject_detail=f"expected={canonical_unit}",
                    observation_type="numeric",
                    value_numeric=None,
                    value_text=None,
                    is_value_redacted=0,
                    unit_raw=None,
                    unit_standardized=None,
                    was_unit_converted=0,
                    was_unit_sentinel=int(is_literal_sentinel),
                    unit_status="observed_unmapped_unit",
                    clinical_range_flag=None,
                )
            if unit_clean == canonical_unit:
                unit_std = canonical_unit
                unit_status = "canonical"
            elif unit_clean in conversions:
                factor = conversions[unit_clean]
                std_dec = dec_val * factor
                unit_std = canonical_unit
                was_converted = 1
                unit_status = "converted"
                self.unit_conversions[(code, unit_clean, canonical_unit)] += 1
            elif unit_clean in incompatible:
                reason = (
                    "INCOMPATIBLE_UNIT_EGFR_ML_MIN"
                    if code == "33914-3" and unit_clean == "mL/min"
                    else "INCOMPATIBLE_UNIT"
                )
                self.quarantined_units[(code, unit_clean, reason)] += 1
                return ObservationNormalizationResult(
                    accepted=False,
                    reject_reason=reason,
                    reject_detail=f"observed={unit_clean};canonical={canonical_unit}",
                    observation_type="numeric",
                    value_numeric=None,
                    value_text=None,
                    is_value_redacted=0,
                    unit_raw=unit_clean,
                    unit_standardized=None,
                    was_unit_converted=0,
                    was_unit_sentinel=int(is_literal_sentinel),
                    unit_status="observed_unmapped_unit",
                    clinical_range_flag=None,
                )
            else:
                reason = "INVALID_HBA1C_UNIT" if code == "4548-4" else "UNSUPPORTED_UNIT"
                self.quarantined_units[(code, unit_clean, reason)] += 1
                return ObservationNormalizationResult(
                    accepted=False,
                    reject_reason=reason,
                    reject_detail=f"observed={unit_clean};canonical={canonical_unit}",
                    observation_type="numeric",
                    value_numeric=None,
                    value_text=None,
                    is_value_redacted=0,
                    unit_raw=unit_clean,
                    unit_standardized=None,
                    was_unit_converted=0,
                    was_unit_sentinel=int(is_literal_sentinel),
                    unit_status="observed_unmapped_unit",
                    clinical_range_flag=None,
                )
        else:
            if unit_clean is None:
                unit_status = "missing_allowed"
            else:
                unit_status = "observed_unmapped_unit"

        # Preserve valid low HbA1c values (including 2.3 and 2.4); flag without clipping.
        range_flag: str | None = None
        if code == "4548-4" and unit_std == "%":
            if std_dec < Decimal("4.0"):
                range_flag = "below_typical_clinical_range"
                self.hba1c_low_flag_count += 1
            elif std_dec > Decimal("15.0"):
                range_flag = "above_typical_clinical_range"
                self.hba1c_high_flag_count += 1

        return ObservationNormalizationResult(
            accepted=True,
            reject_reason=None,
            reject_detail=None,
            observation_type="numeric",
            value_numeric=float(std_dec),
            value_text=None,
            is_value_redacted=0,
            unit_raw=unit_clean,
            unit_standardized=unit_std,
            was_unit_converted=was_converted,
            was_unit_sentinel=int(is_literal_sentinel),
            unit_status=unit_status,
            clinical_range_flag=range_flag,
        )

    def summary(self) -> dict[str, object]:
        unexpected_variants = [
            {
                "code": code,
                "units": [
                    {"unit": u, "row_count": cnt}
                    for u, cnt in counter.most_common()
                ],
            }
            for code, counter in sorted(self.observed_units_by_code.items())
            if len(counter) > 1
        ]
        return {
            "unit_conversions": [
                {"code": c, "from_unit": fu, "to_unit": tu, "row_count": cnt}
                for (c, fu, tu), cnt in self.unit_conversions.most_common()
            ],
            "total_unit_conversions": sum(self.unit_conversions.values()),
            "quarantined_units": [
                {"code": c, "unit": u, "reason_code": r, "row_count": cnt}
                for (c, u, r), cnt in self.quarantined_units.most_common()
            ],
            "total_quarantined_units": sum(self.quarantined_units.values()),
            "sentinel_null_units": [
                {"code": c, "row_count": cnt}
                for c, cnt in self.sentinel_null_units.most_common()
            ],
            "total_sentinel_null_units": sum(self.sentinel_null_units.values()),
            "redacted_text_observations": [
                {"code": c, "row_count": cnt}
                for c, cnt in self.redacted_text_codes.most_common()
            ],
            "total_redacted_text_observations": sum(self.redacted_text_codes.values()),
            "multi_unit_codes_observed_in_input": unexpected_variants,
            "hba1c_below_typical_range_flagged_count": self.hba1c_low_flag_count,
            "hba1c_above_typical_range_flagged_count": self.hba1c_high_flag_count,
        }
