"""Deterministic rule-based clinical question interpreter for CohortIQ Phase 5.2.

IMPORTANT:
- This module is strictly deterministic and rule-based. It does NOT use generative AI,
  large language models (LLMs), external APIs, or network requests.
- It translates only a conservative, explicitly allowlisted grammar of clinical cohort
  questions into validated `CohortQuerySpec` objects.
- It NEVER accesses the database or executes queries automatically.
- It NEVER echoes, logs, or persists the raw input question in responses.
- Any unrecognized meaningful clause is rejected explicitly rather than silently dropped.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.privacy_guard import MIN_COHORT_SIZE
from cohortiq.research.query_builder import build_cohort_explanation

INTERPRETER_MODE = "deterministic_rule_based"
MAX_QUESTION_LENGTH = 500

# ---------------------------------------------------------------------------
# Explicitly allowlisted clinical terminology dictionary
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TermEntry:
    pattern: re.Pattern[str]
    code: str
    label: str
    system_label: str
    canonical_unit: str | None = None


DIAGNOSIS_TERMS: tuple[TermEntry, ...] = (
    TermEntry(
        re.compile(r"\btype\s+(?:2|ii)\s+diabetes\s+mellitus\b", re.IGNORECASE),
        "44054006",
        "Type 2 diabetes mellitus",
        "SNOMED 44054006",
    ),
    TermEntry(
        re.compile(r"\btype\s+(?:2|ii)\s+diabetes\b", re.IGNORECASE),
        "44054006",
        "Type 2 diabetes mellitus",
        "SNOMED 44054006",
    ),
    TermEntry(
        re.compile(r"\bt2dm?\b", re.IGNORECASE),
        "44054006",
        "Type 2 diabetes mellitus",
        "SNOMED 44054006",
    ),
    TermEntry(
        re.compile(r"\bpre-?diabetes\b", re.IGNORECASE),
        "15777000",
        "Prediabetes",
        "SNOMED 15777000",
    ),
    TermEntry(
        re.compile(r"\bdiabetic\s+(?:renal|kidney)\s+disease\b", re.IGNORECASE),
        "127013003",
        "Diabetic renal disease",
        "SNOMED 127013003",
    ),
    TermEntry(
        re.compile(r"\bhyperglycemia\b", re.IGNORECASE),
        "80394007",
        "Hyperglycemia",
        "SNOMED 80394007",
    ),
)

# Reuses approved normalized generic ingredients from query_builder / normalization.
MEDICATION_TERMS: tuple[TermEntry, ...] = (
    TermEntry(
        re.compile(r"\bmetformin\b", re.IGNORECASE),
        "metformin",
        "Metformin (normalized ingredient)",
        "is_metformin = 1",
    ),
    TermEntry(
        re.compile(r"\blisinopril\b", re.IGNORECASE),
        "lisinopril",
        "Lisinopril (normalized ingredient)",
        "generic_name = lisinopril",
    ),
    TermEntry(
        re.compile(r"\bsimvastatin\b", re.IGNORECASE),
        "simvastatin",
        "Simvastatin (normalized ingredient)",
        "generic_name = simvastatin",
    ),
    TermEntry(
        re.compile(r"\bamlodipine\b", re.IGNORECASE),
        "amlodipine",
        "Amlodipine (normalized ingredient)",
        "generic_name = amlodipine",
    ),
    TermEntry(
        re.compile(r"\bhydrochlorothiazide\b", re.IGNORECASE),
        "hydrochlorothiazide",
        "Hydrochlorothiazide (normalized ingredient)",
        "generic_name = hydrochlorothiazide",
    ),
)

LAB_TERMS: tuple[TermEntry, ...] = (
    TermEntry(
        re.compile(r"\bglycated\s+hemoglobin\b", re.IGNORECASE),
        "4548-4",
        "HbA1c",
        "LOINC 4548-4",
        canonical_unit="%",
    ),
    TermEntry(
        re.compile(r"\bhemoglobin\s+a1c\b", re.IGNORECASE),
        "4548-4",
        "HbA1c",
        "LOINC 4548-4",
        canonical_unit="%",
    ),
    TermEntry(
        re.compile(r"\bhb\s*a1c\b", re.IGNORECASE),
        "4548-4",
        "HbA1c",
        "LOINC 4548-4",
        canonical_unit="%",
    ),
    TermEntry(
        re.compile(r"\ba1c\b", re.IGNORECASE),
        "4548-4",
        "HbA1c",
        "LOINC 4548-4",
        canonical_unit="%",
    ),
)

# ---------------------------------------------------------------------------
# Guardrail / rejection patterns (checked before clause parsing)
# ---------------------------------------------------------------------------

CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

SQL_LIKE_RE = re.compile(
    r"(?:"
    r"\bselect\b\s+.+\bfrom\b"
    r"|\bdrop\s+table\b"
    r"|\bunion\s+(?:all\s+)?select\b"
    r"|\binsert\s+into\b"
    r"|\bupdate\s+\w+\s+set\b"
    r"|\bdelete\s+from\b"
    r"|\balter\s+table\b"
    r"|\btruncate\s+table\b"
    r"|;\s*(?:select|drop|delete|insert|update|alter|create|exec|pragma)\b"
    r"|--"
    r"|/\*"
    r"|\*/"
    r"|'\s*or\s*'?\d+'\s*=\s*'?\d+"
    r"|\b1\s*=\s*1\b"
    r"|\bpragma\b"
    r")",
    re.IGNORECASE,
)

PATIENT_TARGETING_RE = re.compile(
    r"(?:"
    r"\bpatient[_\s-]?ids?\b"
    r"|\bpatient[_\s-]?key\b"
    r"|\bssn\b"
    r"|\bsocial\s+security\b"
    r"|\bdriver'?s?\s+licen[cs]e\b"
    r"|\bpassport\b"
    r"|\bfull\s+name\b"
    r"|\bfirst\s+name\b"
    r"|\blast\s+name\b"
    r"|\baddress(?:es)?\b"
    r"|\bzip\s*code\b"
    r"|\bphone\s+number\b"
    r"|\bemail\b"
    r"|\bbirth\s*date\b"
    r"|\bdob\b"
    r"|\bdate\s+of\s+birth\b"
    r"|\bindividual\s+records?\b"
    r"|\braw\s+(?:data|rows?|csv|records?|files?)\b"
    r"|\bexport\b"
    r"|\bdownload\b"
    r"|\bcsv\b"
    r"|\bwho\s+(?:are|is)\s+(?:the\s+)?patients?\b"
    r"|\blist\s+(?:all\s+|the\s+)?patients?\b"
    r"|\bshow\s+(?:me\s+)?(?:the\s+|all\s+)?(?:patient|individual)\s+(?:ids?|records?|names?|rows?)\b"
    r"|\bnames?\s+of\s+(?:the\s+)?patients?\b"
    r"|\bgive\s+me\s+(?:the\s+)?patients?\b"
    r"|\bdump\b"
    r")",
    re.IGNORECASE,
)

NON_FINITE_RE = re.compile(r"\b(?:nan|infinity|inf)\b|(?:\d+e[+-]?\d{3,})", re.IGNORECASE)

UNSUPPORTED_DIABETES_TYPE_RE = re.compile(
    r"\b(?:type\s+(?:1|i)\s+diabetes|t1dm?|gestational\s+diabetes)\b",
    re.IGNORECASE,
)

BARE_DIABETES_RE = re.compile(r"\bdiabet(?:es|ic)\b", re.IGNORECASE)

UNSUPPORTED_UNIT_RE = re.compile(
    r"\b(?:mmol/mol|mmol/l|mg/dl|g/dl|g/l|u/l|iu/l|ml/min)\b",
    re.IGNORECASE,
)

UNSUPPORTED_LAB_RE = re.compile(
    r"\b(?:egfr|gfr|creatinine|glucose|cholesterol|ldl|hdl|triglycerides?|bmi|blood\s+pressure|globulin|alt|ast|alp)\b",
    re.IGNORECASE,
)

UNSUPPORTED_AGGREGATION_RE = re.compile(
    r"\b(?:average|avg|mean|median|percentile|sum|minimum|maximum|std|standard\s+deviation|variance|distribution|histogram|rate|ratio|proportion|percentage\s+of|percent\s+of|trend|over\s+time|compare|comparison|correlat\w*|group\s+by|breakdown|stratify|top\s+\d+)\b",
    re.IGNORECASE,
)

UNSUPPORTED_CAUSAL_RE = re.compile(
    r"\b(?:caus(?:e|es|ed|ing|al)|lead\s+to|leads\s+to|led\s+to|result\s+in|effect\s+of|impact\s+of|improves?|worsens?|reduces?|prevents?|increases?|decreases?|raises?|lowers?|effectiveness|efficacy|because\s+of|due\s+to)\b",
    re.IGNORECASE,
)

UNSUPPORTED_NEGATION_RE = re.compile(
    r"\b(?:not|no|without|never|except|excluding|exclude|neither|nor|lack(?:ing|s)?|absent|missing)\b",
    re.IGNORECASE,
)

UNSUPPORTED_AGE_SEMANTICS_RE = re.compile(
    r"(?:"
    r"\bcurrent(?:ly)?\s+age[ds]?\b"
    r"|\bage\s+today\b"
    r"|\bage\s+at\s+diagnos\w*\b"
    r"|\bat\s+(?:the\s+time\s+of\s+)?diagnos\w*\b"
    r"|\bat\s+observation\b"
    r"|\bat\s+lab\b"
    r"|\bborn\s+(?:before|after|in)\b"
    r")",
    re.IGNORECASE,
)

UNSUPPORTED_RELATIVE_WINDOW_RE = re.compile(
    r"(?:"
    r"\bwithin\s+\d+\s+(?:day|days|week|weeks|month|months|year|years)\b"
    r"|\bsame\s+(?:calendar\s+)?day\b"
    r"|\bon\s+or\s+(?:after|before)\b"
    r"|\b(?:after|before)\s+(?:their\s+|the\s+)?diagnos\w*\b"
    r"|\bprior\s+to\s+(?:their\s+|the\s+)?diagnos\w*\b"
    r")",
    re.IGNORECASE,
)

# Operator patterns ordered longest-first to avoid partial matches.
OPERATOR_TOKEN = r"(?:\b(?:greater\s+than\s+or\s+equal\s+to|more\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+greater\s+than|at\s+least|less\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+less\s+than|at\s+most|up\s+to|strictly\s+greater\s+than|strictly\s+above|strictly\s+over|strictly\s+more\s+than|strictly\s+higher\s+than|strictly\s+less\s+than|strictly\s+below|strictly\s+under|strictly\s+lower\s+than|greater\s+than|more\s+than|higher\s+than|above|over|exceeding|exceeds|less\s+than|fewer\s+than|lower\s+than|below|under|exactly\s+equal\s+to|equal\s+to|equals|exactly)\b|>=|<=|==|>|<|=|≥|≤)"

OPERATOR_MAP: tuple[tuple[str, str], ...] = (
    ("greater than or equal to", ">="),
    ("more than or equal to", ">="),
    ("equal to or greater than", ">="),
    ("at least", ">="),
    (">=", ">="),
    ("≥", ">="),
    ("less than or equal to", "<="),
    ("equal to or less than", "<="),
    ("at most", "<="),
    ("up to", "<="),
    ("<=", "<="),
    ("≤", "<="),
    ("strictly greater than", ">"),
    ("strictly above", ">"),
    ("strictly over", ">"),
    ("strictly more than", ">"),
    ("strictly higher than", ">"),
    ("greater than", ">"),
    ("more than", ">"),
    ("higher than", ">"),
    ("above", ">"),
    ("over", ">"),
    ("exceeding", ">"),
    ("exceeds", ">"),
    (">", ">"),
    ("strictly less than", "<"),
    ("strictly below", "<"),
    ("strictly under", "<"),
    ("strictly lower than", "<"),
    ("less than", "<"),
    ("fewer than", "<"),
    ("lower than", "<"),
    ("below", "<"),
    ("under", "<"),
    ("<", "<"),
    ("exactly equal to", "="),
    ("equal to", "="),
    ("equals", "="),
    ("exactly", "="),
    ("==", "="),
    ("=", "="),
)

AGE_BETWEEN_RE = re.compile(
    r"\b(?:aged?|ages?)\s+(?:between\s+)?(\d{1,3})\s+(?:and|to)\s+(\d{1,3})(?:\s+years?(?:\s+old)?)?(?:\s+(?:old\s+)?(?:when\s+(?:they\s+)?(?:started|starting|initiating)|at\s+(?:first\s+|earliest\s+)?(?:medication|treatment|metformin|lisinopril|simvastatin|amlodipine|hydrochlorothiazide)?\s*(?:start|initiation)))?",
    re.IGNORECASE,
)

AGE_MIN_RE = re.compile(
    r"(?:"
    r"\b(?:aged?|age)\s*(\d{1,3})\s*(?:\+|or\s+over|or\s+older|and\s+over|and\s+older|years?\s+(?:old\s+)?or\s+(?:over|older))\b"
    r"|\b(?:aged?|age)\s*(?:>=|≥|at\s+least)\s*(\d{1,3})(?:\s+years?(?:\s+old)?)?\b"
    r"|\bat\s+least\s+(\d{1,3})\s+years?\s*(?:of\s+age|old)\b"
    r"|\b(\d{1,3})\s*(?:years?\s+old\s+)?(?:or\s+over|or\s+older|and\s+older|and\s+over)\b"
    r")",
    re.IGNORECASE,
)

AGE_MAX_RE = re.compile(
    r"(?:"
    r"\b(?:aged?|age)\s*(?:<=|≤|at\s+most|up\s+to)\s*(\d{1,3})(?:\s+years?(?:\s+old)?)?\b"
    r"|\b(?:aged?|age)\s*(\d{1,3})\s*(?:or\s+younger|or\s+under|and\s+younger)\b"
    r"|\bat\s+most\s+(\d{1,3})\s+years?\s*(?:of\s+age|old)\b"
    r")",
    re.IGNORECASE,
)

ADULT_RE = re.compile(r"\badults?\b", re.IGNORECASE)

# Age wording attached to medication initiation (consumed cleanly after med names are masked).
MED_INIT_QUALIFIER_RE = re.compile(
    r"\b(?:when\s+(?:they\s+)?(?:first\s+)?(?:started|starting|initiated|initiating)(?:\s+(?:on\s+)?(?:medication|treatment|therapy))?|at\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:medication|treatment|therapy\s+)?(?:start(?:\s+date)?|initiation(?:\s+date)?|date)?|at\s+(?:medication|treatment|therapy)\s+(?:start|initiation)|on\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:medication|treatment|therapy\s+)?(?:start(?:\s+date)?|initiation(?:\s+date)?|date))\b",
    re.IGNORECASE,
)

# Temporal phrases run AFTER medication terms are masked, so matched med names appear as spaces.
TEMPORAL_AFTER_RE = re.compile(
    r"(?:"
    r"\b(?:on\s+a\s+)?strictly\s+later\s+(?:calendar\s+)?day\s+than\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:(?:medication|treatment|therapy|drug|prescription)\s+)?(?:start\s+)?date\b"
    r"|\bstrictly\s+(?:after|following)\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:(?:medication|treatment|therapy|drug|prescription)\s+)?(?:start\s+)?(?:date|initiation)\b"
    r"|\b(?:after|following)\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:(?:medication|treatment|therapy|drug|prescription)\s+)?(?:start\s+)?(?:date|initiation)\b"
    r"|\b(?:strictly\s+)?after\s+(?:starting|initiating)(?:\s+(?:medication|treatment|therapy|drug))?\b"
    r"|\bpost[- ]initiation\b"
    r"|\bstrictly\s+after\b"
    r")",
    re.IGNORECASE,
)

TEMPORAL_BEFORE_RE = re.compile(
    r"(?:"
    r"\b(?:on\s+a\s+)?strictly\s+earlier\s+(?:calendar\s+)?day\s+than\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:(?:medication|treatment|therapy|drug|prescription)\s+)?(?:start\s+)?date\b"
    r"|\b(?:strictly\s+)?(?:before|prior\s+to)\s+(?:their\s+|the\s+)?(?:first|earliest|initial)\s+(?:(?:medication|treatment|therapy|drug|prescription)\s+)?(?:start\s+)?(?:date|initiation)\b"
    r"|\b(?:strictly\s+)?(?:before|prior\s+to)\s+(?:starting|initiating)(?:\s+(?:medication|treatment|therapy|drug))?\b"
    r"|\bpre[- ]initiation\b"
    r"|\bstrictly\s+before\b"
    r")",
    re.IGNORECASE,
)

TEMPORAL_ANY_RE = re.compile(r"\bon\s+any\s+(?:calendar\s+)?date\b", re.IGNORECASE)

LAB_CLAUSE_RE = re.compile(
    rf"(?P<op>{OPERATOR_TOKEN})\s*(?P<val>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>%|percent(?:age)?)?",
    re.IGNORECASE,
)

OPERATOR_ONLY_RE = re.compile(rf"\b(?:{OPERATOR_TOKEN})\b", re.IGNORECASE)
QUANTIFIER_FILLER_RE = re.compile(r"\b(?:at\s+least\s+one|one\s+or\s+more)\b", re.IGNORECASE)
PERCENT_UNIT_RE = re.compile(r"(?:%|\bpercent(?:age)?\b)", re.IGNORECASE)
DISJUNCTION_RE = re.compile(r"\b(?:or|either)\b", re.IGNORECASE)

# Harmless grammatical filler tokens stripped ONLY during final residual checking.
FILLER_TOKENS: frozenset[str] = frozenset(
    {
        "how", "many", "count", "number", "total", "distinct", "unique",
        "patients", "patient", "people", "individuals", "cohort",
        "of", "with", "who", "had", "have", "has", "were", "was", "are", "is", "be", "been",
        "a", "an", "the", "their", "them", "they", "that", "this", "these", "those", "whose", "which",
        "on", "in", "for", "and", "to", "by", "from", "at", "as", "into", "of",
        "any", "all", "ever", "one", "more", "reading", "readings",
        "measured", "measure", "observed", "observation", "observations",
        "lab", "labs", "test", "tests", "result", "results", "value", "values", "level", "levels",
        "diagnosis", "diagnoses", "diagnosed",
        "prescription", "prescriptions", "prescribed", "taking", "exposed", "exposure",
        "medication", "medications", "drug", "treatment", "therapy",
        "start", "started", "starting", "initiated", "initiating", "initiation",
        "first", "earliest", "initial", "date", "calendar", "day", "days",
        "when", "while", "during", "then", "also", "plus",
        "please", "find", "calculate", "get", "return", "tell", "me", "what", "there", "show",
        "only", "both", "using", "given", "recorded", "documented", "having", "received",
        "years", "year", "old", "age", "aged", "unit", "units",
    }
)

RESIDUAL_TOKEN_RE = re.compile(r"[A-Za-z0-9_%>=<≥≤+\-.]+")

# Predefined clickable example questions (never auto-executed).
SUGGESTED_QUESTIONS: tuple[dict[str, str], ...] = (
    {
        "id": "type2_diabetes",
        "label": "Type 2 diabetes count",
        "question": "How many patients have type 2 diabetes?",
    },
    {
        "id": "metformin_patients",
        "label": "Metformin count",
        "question": "How many patients were prescribed metformin?",
    },
    {
        "id": "hba1c_gt_6_5",
        "label": "HbA1c above 6.5%",
        "question": "How many patients have at least one HbA1c above 6.5%?",
    },
    {
        "id": "mandatory",
        "label": "Mandatory research question",
        "question": (
            "How many patients aged 18 or over when they started metformin, with type 2 diabetes, "
            "had at least one HbA1c above 5.7% after their first metformin date?"
        ),
    },
)


def list_suggested_questions() -> list[dict[str, str]]:
    """Return safe predefined example questions for the Research Studio UI."""
    return [dict(item) for item in SUGGESTED_QUESTIONS]


def _normalize_operator(raw_op: str) -> str:
    collapsed = re.sub(r"\s+", " ", raw_op.strip().lower())
    for phrase, sym in OPERATOR_MAP:
        if collapsed == phrase:
            return sym
    raise ValueError("Unsupported operator phrase.")


def _mask_span(chars: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        chars[i] = " "


def _result_non_ready(
    status: str,
    code: str,
    message: str,
    guidance: list[str],
) -> dict[str, Any]:
    """Build a strictly allowlisted non-ready response (never returns partial query)."""
    return {
        "status": status,
        "interpreter_mode": INTERPRETER_MODE,
        "code": code,
        "message": message,
        "guidance": guidance,
        "query": None,
        "criteria": [],
        "explanation": None,
    }


def _build_criteria_cards(spec: CohortQuerySpec) -> list[dict[str, str]]:
    """Convert a validated `CohortQuerySpec` into readable UI criteria cards."""
    cards: list[dict[str, str]] = []
    if spec.diagnosis_code == "44054006":
        cards.append({"domain": "Diagnosis", "label": "Type 2 diabetes mellitus", "detail": "SNOMED 44054006 (any date)"})
    elif spec.diagnosis_code == "15777000":
        cards.append({"domain": "Diagnosis", "label": "Prediabetes", "detail": "SNOMED 15777000 (any date)"})
    elif spec.diagnosis_code == "127013003":
        cards.append({"domain": "Diagnosis", "label": "Diabetic renal disease", "detail": "SNOMED 127013003 (any date)"})
    elif spec.diagnosis_code == "80394007":
        cards.append({"domain": "Diagnosis", "label": "Hyperglycemia", "detail": "SNOMED 80394007 (any date)"})

    if spec.medication_ingredient:
        if spec.medication_ingredient == "metformin":
            cards.append({"domain": "Medication", "label": "Metformin", "detail": "Normalized is_metformin = 1 (incl. combination products)"})
        else:
            cards.append({"domain": "Medication", "label": spec.medication_ingredient.title(), "detail": f"Normalized generic name: {spec.medication_ingredient}"})

    if spec.min_age_at_med_start is not None or spec.max_age_at_med_start is not None:
        if spec.min_age_at_med_start is not None and spec.max_age_at_med_start is not None:
            age_txt = f"Age {spec.min_age_at_med_start} to {spec.max_age_at_med_start} (inclusive)"
        elif spec.min_age_at_med_start is not None:
            age_txt = f"Age >= {spec.min_age_at_med_start} (inclusive)"
        else:
            age_txt = f"Age <= {spec.max_age_at_med_start} (inclusive)"
        cards.append({
            "domain": "Age Policy",
            "label": age_txt,
            "detail": "Exact calendar age on earliest medication START date (March 1 leap-day rule)",
        })

    if spec.lab_code == "4548-4":
        detail_parts = ["LOINC 4548-4"]
        if spec.lab_unit:
            detail_parts.append(f"unit {spec.lab_unit}")
        if spec.lab_operator and spec.lab_threshold is not None:
            label = f"HbA1c {spec.lab_operator} {spec.lab_threshold}{spec.lab_unit or ''}"
        else:
            label = "HbA1c (any numeric value)"
        cards.append({"domain": "Observation", "label": label, "detail": " · ".join(detail_parts)})

    if spec.has_medication_filter and spec.lab_code is not None:
        temp_labels = {
            "after": ("Strictly after first medication date", "Observation calendar date > earliest medication START date"),
            "before": ("Strictly before first medication date", "Observation calendar date < earliest medication START date"),
            "any": ("Any calendar date", "No medication-relative date restriction"),
        }
        t_lbl, t_det = temp_labels.get(spec.temporal_relation or "any", temp_labels["any"])
        cards.append({"domain": "Timing", "label": t_lbl, "detail": t_det})

    cards.append({
        "domain": "Privacy & Counting",
        "label": f"Distinct patients · k >= {MIN_COHORT_SIZE}",
        "detail": "Counts below 10 return an identical suppressed response upon execution",
    })
    return cards


def interpret_question(question: Any) -> dict[str, Any]:
    """Deterministically translate a natural-language question into a validated query spec.

    Returns one of four explicit statuses: `ready`, `needs_clarification`, `unsupported`,
    or `invalid`. Never executes a query, never accesses the DB, and never echoes the input.
    """
    if not isinstance(question, str):
        return _result_non_ready(
            "invalid",
            "INVALID_QUESTION",
            "The research question must be a plain text string.",
            ["Submit a single plain text question under the character limit."],
        )

    if CONTROL_CHAR_RE.search(question):
        return _result_non_ready(
            "invalid",
            "INVALID_CHARACTERS",
            "The question contains disallowed control characters.",
            ["Remove control characters and submit standard text only."],
        )

    normalized = re.sub(r"\s+", " ", question).strip()
    if not normalized:
        return _result_non_ready(
            "invalid",
            "EMPTY_QUESTION",
            "Please enter a clinical research question before interpreting.",
            ["Try one of the suggested example questions below the composer."],
        )

    if len(normalized) > MAX_QUESTION_LENGTH:
        return _result_non_ready(
            "invalid",
            "QUESTION_TOO_LONG",
            f"The question exceeds the maximum allowed length of {MAX_QUESTION_LENGTH} characters.",
            ["Shorten the question to focus on diagnosis, medication, age, and HbA1c criteria."],
        )

    # Reject prohibited SQL-like input, patient-level targeting, and non-finite constants first.
    if SQL_LIKE_RE.search(normalized):
        return _result_non_ready(
            "invalid",
            "SQL_NOT_ALLOWED",
            "Raw SQL syntax and database commands are not permitted in Research Studio.",
            ["Ask for an aggregate patient cohort using plain clinical terminology."],
        )

    if PATIENT_TARGETING_RE.search(normalized):
        return _result_non_ready(
            "invalid",
            "INDIVIDUAL_TARGETING_PROHIBITED",
            "Requests for patient identifiers, individual records, personal details, or raw exports are prohibited.",
            ["CohortIQ only supports privacy-guarded aggregate patient counts (minimum cohort size: 10)."],
        )

    if NON_FINITE_RE.search(normalized):
        return _result_non_ready(
            "invalid",
            "NON_FINITE_NUMBER",
            "Non-finite or out-of-range numeric constants are not permitted.",
            ["Use standard finite numeric thresholds (for example, 5.7% or 6.5%)."],
        )

    # Early checks for clearly unsupported semantic categories.
    if UNSUPPORTED_CAUSAL_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_CAUSAL_CLAIM",
            "Causal inference and treatment-effect questions are outside the cohort count engine.",
            ["Rephrase as a descriptive distinct-patient cohort count using supported criteria."],
        )

    if UNSUPPORTED_AGGREGATION_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_AGGREGATION",
            "Only distinct eligible patient counts are supported; averages, rates, trends, and comparisons are unavailable.",
            ["Ask 'How many patients ...' with supported diagnosis, medication, age, or HbA1c filters."],
        )

    if UNSUPPORTED_NEGATION_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_NEGATION",
            "Negated or exclusion criteria (such as 'not', 'without', or 'excluding') are not supported.",
            ["State positive inclusion criteria only."],
        )

    if UNSUPPORTED_DIABETES_TYPE_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_DIAGNOSIS",
            "Only supported SNOMED diagnoses (such as type 2 diabetes, SNOMED 44054006) can be interpreted.",
            ["Use 'type 2 diabetes' or 'T2D' when referring to SNOMED 44054006."],
        )

    if UNSUPPORTED_AGE_SEMANTICS_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_AGE_SEMANTICS",
            "Age filtering is supported only at earliest medication initiation date, not current age or age at diagnosis.",
            ["Specify age relative to starting the medication (for example, 'aged 18 or over when they started metformin')."],
        )

    if UNSUPPORTED_RELATIVE_WINDOW_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_TEMPORAL_WINDOW",
            "Bounded windows (such as 'within 6 months'), same-day checks, and diagnosis-relative dates are not supported.",
            ["Use 'strictly after their first <medication> date' or 'strictly before their first <medication> date'."],
        )

    if UNSUPPORTED_UNIT_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_UNIT",
            "Only percentage units ('%' / 'percent') are supported for HbA1c in the deterministic interpreter.",
            ["Express HbA1c thresholds in percent (for example, 'HbA1c above 5.7%')."],
        )

    if UNSUPPORTED_LAB_RE.search(normalized):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_OBSERVATION",
            "The Research Studio interpreter currently supports HbA1c (LOINC 4548-4) observations only.",
            ["Use the Research Lab custom query builder with explicit LOINC codes for other normalized observations."],
        )

    # Working character buffer for conservative span tracking.
    residual = list(normalized)

    # 1. Strip harmless 'at least one' / 'one or more' quantifier before operator extraction.
    for m in QUANTIFIER_FILLER_RE.finditer("".join(residual)):
        _mask_span(residual, m.start(), m.end())

    # 2. Extract diagnoses (check bare 'diabetes' AFTER matching explicit terms).
    matched_diagnoses: list[TermEntry] = []
    for entry in DIAGNOSIS_TERMS:
        for m in list(entry.pattern.finditer("".join(residual))):
            matched_diagnoses.append(entry)
            _mask_span(residual, m.start(), m.end())

    if BARE_DIABETES_RE.search("".join(residual)):
        return _result_non_ready(
            "needs_clarification",
            "AMBIGUOUS_DIABETES",
            "The term 'diabetes' is ambiguous and is never assumed to mean type 2 diabetes.",
            ["Specify 'type 2 diabetes' (SNOMED 44054006) explicitly to build a validated cohort query."],
        )

    unique_diag_codes = sorted({e.code for e in matched_diagnoses})
    diagnosis_code = unique_diag_codes[0] if len(unique_diag_codes) == 1 else None

    # 3. Extract medications.
    matched_meds: list[TermEntry] = []
    for entry in MEDICATION_TERMS:
        for m in list(entry.pattern.finditer("".join(residual))):
            matched_meds.append(entry)
            _mask_span(residual, m.start(), m.end())

    unique_med_ings = sorted({e.code for e in matched_meds})
    medication_ingredient = unique_med_ings[0] if len(unique_med_ings) == 1 else None

    # 4. Extract temporal relations (strictly after / before / any relative to first med date).
    temporal_hits: list[str] = []
    for m in list(TEMPORAL_AFTER_RE.finditer("".join(residual))):
        temporal_hits.append("after")
        _mask_span(residual, m.start(), m.end())
    for m in list(TEMPORAL_BEFORE_RE.finditer("".join(residual))):
        temporal_hits.append("before")
        _mask_span(residual, m.start(), m.end())
    for m in list(TEMPORAL_ANY_RE.finditer("".join(residual))):
        temporal_hits.append("any")
        _mask_span(residual, m.start(), m.end())

    unique_temporals = sorted(set(temporal_hits))
    if len(unique_temporals) > 1:
        return _result_non_ready(
            "needs_clarification",
            "CONFLICTING_TEMPORAL_CRITERIA",
            "Multiple conflicting timing constraints were detected.",
            ["Specify a single timing rule: 'after first <medication> date' or 'before first <medication> date'."],
        )
    temporal_relation = unique_temporals[0] if unique_temporals else None

    # 5. Extract age criteria (before lab operator extraction so 'over'/'at least' do not collide).
    min_age: int | None = None
    max_age: int | None = None
    saw_adult = False
    age_hits = 0

    for m in list(AGE_BETWEEN_RE.finditer("".join(residual))):
        age_hits += 1
        a, b = int(m.group(1)), int(m.group(2))
        if a > b or a < 0 or b > 150:
            return _result_non_ready(
                "invalid",
                "INVALID_AGE_RANGE",
                "The supplied age range is invalid (must be integers between 0 and 150 with min <= max).",
                ["Provide a valid age range such as 'aged between 18 and 65'."],
            )
        min_age, max_age = a, b
        _mask_span(residual, m.start(), m.end())

    for m in list(AGE_MIN_RE.finditer("".join(residual))):
        age_hits += 1
        raw_num = next(g for g in m.groups() if g is not None)
        val = int(raw_num)
        if val < 0 or val > 150:
            return _result_non_ready(
                "invalid",
                "INVALID_AGE_RANGE",
                "Age values must be between 0 and 150.",
                ["Use a realistic minimum age such as 18."],
            )
        min_age = val if min_age is None else max(min_age, val)
        _mask_span(residual, m.start(), m.end())

    for m in list(AGE_MAX_RE.finditer("".join(residual))):
        age_hits += 1
        raw_num = next(g for g in m.groups() if g is not None)
        val = int(raw_num)
        if val < 0 or val > 150:
            return _result_non_ready(
                "invalid",
                "INVALID_AGE_RANGE",
                "Age values must be between 0 and 150.",
                ["Use a realistic maximum age such as 65."],
            )
        max_age = val if max_age is None else min(max_age, val)
        _mask_span(residual, m.start(), m.end())

    for m in list(ADULT_RE.finditer("".join(residual))):
        saw_adult = True
        _mask_span(residual, m.start(), m.end())

    if saw_adult and min_age is None:
        min_age = 18

    if age_hits > 1 and min_age is not None and max_age is not None and min_age > max_age:
        return _result_non_ready(
            "invalid",
            "INVALID_AGE_RANGE",
            "The minimum age cannot exceed the maximum age.",
            ["Adjust the age criteria so minimum age <= maximum age."],
        )

    # Consume clean medication-initiation phrasing (e.g., "when they started metformin").
    for m in list(MED_INIT_QUALIFIER_RE.finditer("".join(residual))):
        _mask_span(residual, m.start(), m.end())

    # 6. Extract lab terminology and numeric comparison clause BEFORE checking
    # disjunctions so valid phrases like "greater than or equal to" are consumed first.
    matched_labs: list[TermEntry] = []
    for entry in LAB_TERMS:
        for m in list(entry.pattern.finditer("".join(residual))):
            matched_labs.append(entry)
            _mask_span(residual, m.start(), m.end())

    lab_code = matched_labs[0].code if matched_labs else None

    # 7. Extract numeric threshold + operator + optional unit.
    lab_op: str | None = None
    lab_thr: float | None = None
    lab_unit: str | None = None
    clause_matches = list(LAB_CLAUSE_RE.finditer("".join(residual)))

    if len(clause_matches) > 1:
        return _result_non_ready(
            "unsupported",
            "MULTIPLE_LAB_THRESHOLDS",
            "Only one numeric observation threshold can be specified per cohort query.",
            ["Specify a single comparison such as 'HbA1c above 5.7%'."],
        )

    if len(clause_matches) == 1:
        cm = clause_matches[0]
        raw_op = cm.group("op")
        raw_val = cm.group("val")
        raw_unit = cm.group("unit")
        if lab_code is None:
            return _result_non_ready(
                "needs_clarification",
                "MISSING_LAB_CONCEPT",
                "A numeric threshold was detected without a supported observation name.",
                ["Specify which supported observation the threshold applies to (for example, 'HbA1c above 5.7%')."],
            )
        try:
            thr_val = float(raw_val)
        except ValueError:
            return _result_non_ready(
                "invalid",
                "INVALID_THRESHOLD",
                "The numeric threshold could not be parsed safely.",
                ["Use a standard decimal number such as 5.7 or 6.5."],
            )
        if not math.isfinite(thr_val):
            return _result_non_ready(
                "invalid",
                "NON_FINITE_NUMBER",
                "Numeric thresholds must be finite.",
                ["Use a finite decimal number such as 5.7 or 6.5."],
            )
        lab_op = _normalize_operator(raw_op)
        lab_thr = thr_val
        if raw_unit:
            lab_unit = "%"
        _mask_span(residual, cm.start(), cm.end())
    else:
        # Check for incomplete operator phrase (e.g., "HbA1c above %" or "HbA1c above").
        if lab_code is not None and OPERATOR_ONLY_RE.search("".join(residual)):
            return _result_non_ready(
                "needs_clarification",
                "MISSING_THRESHOLD",
                "A comparison operator was specified for HbA1c without a numeric threshold.",
                ["Include a numeric threshold and percent unit (for example, 'HbA1c above 6.5%')."],
            )
        # Consume standalone '%' / 'percent' if user wrote "HbA1c in %" without threshold.
        if lab_code is not None:
            for pm in list(PERCENT_UNIT_RE.finditer("".join(residual))):
                lab_unit = "%"
                _mask_span(residual, pm.start(), pm.end())

    # 8. Check for disjunctions ('or', 'either') BEFORE multi-entity errors so
    # "type 2 diabetes or prediabetes" reports UNSUPPORTED_DISJUNCTION accurately.
    if DISJUNCTION_RE.search("".join(residual)):
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_DISJUNCTION",
            "Disjunctive ('or' / 'either') cohort conditions are not supported by the current query engine.",
            ["Use conjunctive ('and') inclusion criteria or run separate queries."],
        )

    if len(unique_diag_codes) > 1:
        return _result_non_ready(
            "unsupported",
            "MULTIPLE_DIAGNOSES",
            "Combining multiple diagnosis codes in one question is not supported by the current cohort engine.",
            ["Ask about one supported diagnosis at a time."],
        )

    if len(unique_med_ings) > 1:
        return _result_non_ready(
            "unsupported",
            "MULTIPLE_MEDICATIONS",
            "Combining multiple medication ingredients in one question is not supported by the current cohort engine.",
            ["Ask about one supported medication ingredient at a time."],
        )

    # Require explicit unit (%) whenever an HbA1c threshold is supplied.
    if lab_code == "4548-4" and lab_thr is not None and lab_unit is None:
        return _result_non_ready(
            "needs_clarification",
            "MISSING_HBA1C_UNIT",
            "Please specify the unit for the HbA1c threshold explicitly ('%' or 'percent').",
            ["Example: 'HbA1c above 5.7%' or 'HbA1c greater than or equal to 6.5 percent'."],
        )

    # 9. Validate cross-field semantic prerequisites before returning anything executable.
    if (min_age is not None or max_age is not None) and medication_ingredient is None:
        return _result_non_ready(
            "needs_clarification",
            "AGE_REQUIRES_MEDICATION",
            "Age filtering is defined strictly at earliest medication initiation date, so a medication criterion is required.",
            ["Add a supported medication such as 'metformin' (for example, 'aged 18 or over when they started metformin')."],
        )

    if temporal_relation in ("after", "before") and (medication_ingredient is None or lab_code is None):
        return _result_non_ready(
            "needs_clarification",
            "TEMPORAL_REQUIRES_MED_AND_LAB",
            "Relative timing ('after' or 'before') requires both a medication criterion and an HbA1c observation.",
            ["Include both a supported medication (e.g., metformin) and HbA1c (LOINC 4548-4)."],
        )

    if diagnosis_code is None and medication_ingredient is None and lab_code is None:
        return _result_non_ready(
            "needs_clarification",
            "NO_CLINICAL_CRITERIA",
            "No supported diagnosis, medication, or HbA1c criterion was recognized.",
            [
                "Supported terms include 'type 2 diabetes' (or 'T2D'), 'metformin', and 'HbA1c' (or 'A1c', 'glycated hemoglobin').",
                "Try one of the clickable example questions to see the supported grammar.",
            ],
        )

    # 10. Conservative residual-clause check (never silently drop unrecognized constraints).
    residual_text = "".join(residual)
    residual_tokens = [
        tok.strip(".,;:?!()[]{}\"'").lower()
        for tok in RESIDUAL_TOKEN_RE.findall(residual_text)
    ]
    meaningful_leftovers = [
        tok for tok in residual_tokens
        if tok and tok not in FILLER_TOKENS
    ]
    if meaningful_leftovers:
        return _result_non_ready(
            "unsupported",
            "UNSUPPORTED_CLAUSE",
            "The question contains additional wording or criteria outside the supported deterministic grammar.",
            [
                "CohortIQ never silently drops unrecognized criteria.",
                "Remove extra qualifiers or use the Research Lab builder for supported coded filters.",
            ],
        )

    # 11. Build and validate through the authoritative CohortQuerySpec validator.
    query_dict: dict[str, Any] = {}
    if diagnosis_code is not None:
        query_dict["diagnosis_code"] = diagnosis_code
    if medication_ingredient is not None:
        query_dict["medication_ingredient"] = medication_ingredient
    if min_age is not None:
        query_dict["min_age_at_med_start"] = min_age
    if max_age is not None:
        query_dict["max_age_at_med_start"] = max_age
    if lab_code is not None:
        query_dict["lab_code"] = lab_code
    if lab_unit is not None:
        query_dict["lab_unit"] = lab_unit
    if lab_op is not None:
        query_dict["lab_operator"] = lab_op
    if lab_thr is not None:
        query_dict["lab_threshold"] = lab_thr
    if temporal_relation is not None:
        query_dict["temporal_relation"] = temporal_relation
    elif medication_ingredient is not None and lab_code is not None:
        query_dict["temporal_relation"] = "any"

    try:
        spec = CohortQuerySpec.from_dict(query_dict)
    except QueryValidationError:
        return _result_non_ready(
            "invalid",
            "INVALID_QUERY_COMBINATION",
            "The interpreted criteria could not be validated by the cohort query engine.",
            ["Review the clinical criteria and try one of the supported question patterns."],
        )

    explanation = build_cohort_explanation(spec)
    return {
        "status": "ready",
        "interpreter_mode": INTERPRETER_MODE,
        "code": "INTERPRETED",
        "message": "Question interpreted and validated deterministically. Review criteria and confirm before executing.",
        "guidance": [],
        "query": query_dict,
        "criteria": _build_criteria_cards(spec),
        "explanation": explanation["summary"],
    }
