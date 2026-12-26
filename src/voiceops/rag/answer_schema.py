"""Structured output models and validation for grounded RAG answers."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SOURCE_LABEL_PATTERN = re.compile(r"\[Source\s+(\d+)\]")
SOURCE_LABEL_NORMALIZE_PATTERN = re.compile(r"^\[?\s*Source\s+(\d+)\s*\]?$")


def _normalize_source_label(label: str) -> str:
    """Normalize '[Source 1]' and 'Source 1' to 'Source 1' without relaxing validation."""

    match = SOURCE_LABEL_NORMALIZE_PATTERN.match(label.strip())
    if match:
        return f"Source {match.group(1)}"
    return label.strip()

EvidenceCategory = Literal[
    "procedure",
    "control",
    "exception",
    "record",
    "verification",
    "limitation",
    "synthetic_disclosure",
]


class EvidenceCoverageItem(BaseModel):
    """One relevant requirement supported by retrieved SOP evidence."""

    model_config = ConfigDict(extra="forbid")

    category: EvidenceCategory
    requirement: str = Field(min_length=1)
    source_labels: list[str] = Field(min_length=1)
    included_in_answer: bool


class GroundedAnswer(BaseModel):
    """Gemini's answer and its structured evidence-coverage review."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1)
    evidence_coverage: list[EvidenceCoverageItem]
    unverified_requirements: list[str]


def get_context_source_labels(context: str) -> set[str]:
    """Return source labels that actually exist in retrieved context."""

    return {
        f"Source {number}"
        for number in SOURCE_LABEL_PATTERN.findall(context)
    }


def parse_grounded_answer(
    response: object,
    context: str,
) -> GroundedAnswer:
    """Parse Gemini structured output and validate its source references."""

    parsed = getattr(response, "parsed", None)

    if isinstance(parsed, GroundedAnswer):
        result = parsed
    elif isinstance(parsed, dict):
        result = GroundedAnswer.model_validate(parsed)
    else:
        response_text = getattr(response, "text", None)

        if not isinstance(response_text, str) or not response_text.strip():
            raise ValueError("Gemini returned an empty structured answer.")

        result = GroundedAnswer.model_validate_json(response_text)

    if not result.answer.strip():
        raise ValueError("Gemini returned an empty answer.")

    available_labels = get_context_source_labels(context)

    for item in result.evidence_coverage:
        if not item.included_in_answer:
            raise ValueError(
                "Gemini identified supported evidence that was not "
                f"included in the answer: {item.requirement}"
            )

        normalized_labels = [_normalize_source_label(label) for label in item.source_labels]
        invalid_labels = set(normalized_labels) - available_labels

        if invalid_labels:
            raise ValueError(
                "Evidence coverage contains source labels that are "
                f"not present in the retrieved context: {sorted(invalid_labels)}"
            )

        item.source_labels = normalized_labels

    answer_labels = {
        f"Source {number}"
        for number in SOURCE_LABEL_PATTERN.findall(result.answer)
    }

    invalid_answer_labels = answer_labels - available_labels

    if invalid_answer_labels:
        raise ValueError(
            "The generated answer cites sources that are not present "
            f"in the retrieved context: {sorted(invalid_answer_labels)}"
        )

    return result
