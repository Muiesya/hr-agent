"""Deterministic hard-condition rules and validation of model judgment."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class EvaluationError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Evidence:
    id: int
    field: str
    excerpt: str
    source: str


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class HardRule(Shape):
    accept: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=20)
    reject: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(max_length=20)
    fields: list[Literal["skills", "education", "work", "projects", "response", "verified"]] = Field(min_length=1)
    match_mode: Literal["exact", "token"] = Field(alias="matchMode", default="exact")


def hard_rule_matcher(terms, mode):
    if mode == "exact" or not terms:
        return terms.__contains__
    alternatives = "|".join(map(re.escape, sorted(terms)))
    # Treat language suffixes and dotted identifiers as parts of a skill token.
    return re.compile(rf"(?<![\w.+#])(?:{alternatives})(?![\w+#]|\.\w)").search


def determine_hard(requirement, evidence):
    config = requirement.get("rule_config")
    if not config:
        return {"result": "unknown", "reason": "no_published_deterministic_rule", "citations": []}
    try:
        rule = HardRule.model_validate(config)
    except ValidationError as error:
        raise EvaluationError("invalid_job_rule") from error
    accepts = {text.casefold() for text in rule.accept}
    rejects = {text.casefold() for text in rule.reject}
    if accepts & rejects:
        raise EvaluationError("invalid_job_rule")
    accepts_value = hard_rule_matcher(accepts, rule.match_mode)
    rejects_value = hard_rule_matcher(rejects, rule.match_mode)
    citations = []
    supported = set()
    for item in evidence:
        if item.field not in rule.fields:
            continue
        value = item.excerpt.strip().casefold()
        positive = accepts_value(value)
        negative = rejects_value(value)
        if not (positive or negative):
            continue
        if positive:
            supported.add("supports")
        if negative:
            supported.add("contradicts")
        # The persistence key allows only one link per evidence ID.
        relationship = "context" if positive and negative else ("supports" if positive else "contradicts")
        citations.append({"id": item.id, "relationship": relationship})
    if len(supported) == 2:
        result, reason = "conflict", "both_explicit_outcomes_are_supported"
    elif "supports" in supported:
        result, reason = "met", "published_rule_accepts_evidence"
    elif "contradicts" in supported:
        result, reason = "unmet", "published_rule_rejects_evidence"
    else:
        result, reason = "unknown", "no_explicit_rule_match"
    return {"result": result, "reason": reason, "citations": citations}


class Citation(Shape):
    id: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=8000)


class RequirementResult(Shape):
    id: int = Field(ge=1)
    result: Literal["met", "unmet", "unknown", "conflict"]
    rationale: str = Field(min_length=1, max_length=2000)
    citations: list[Citation] = Field(max_length=16)


class DimensionResult(Shape):
    id: int = Field(ge=1)
    status: Literal["scored", "unknown", "conflict"]
    score: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] | None
    rationale: str = Field(min_length=1, max_length=2000)
    strengths: str = Field(max_length=2000)
    limitations: str = Field(max_length=2000)
    citations: list[Citation] = Field(max_length=16)

    @model_validator(mode="after")
    def score_requires_a_reasoned_judgment(self):
        if (self.status == "scored") != (self.score is not None):
            raise ValueError("score and status disagree")
        return self


class ModelResult(Shape):
    requirements: list[RequirementResult] = Field(max_length=100)
    dimensions: list[DimensionResult] = Field(max_length=100)


def validate_model(raw, requirement_ids, dimension_ids, allowed):
    try:
        output = ModelResult.model_validate(raw)
    except ValidationError as error:
        raise EvaluationError("invalid_model_output") from error
    for items, expected in ((output.requirements, requirement_ids), (output.dimensions, dimension_ids)):
        received = [item.id for item in items]
        if len(received) != len(set(received)) or set(received) != set(expected):
            raise EvaluationError("invalid_model_output")
        for item in items:
            state = item.result if isinstance(item, RequirementResult) else item.status
            distinct = {citation.id for citation in item.citations}
            minimum = 2 if state == "conflict" else (0 if state == "unknown" else 1)
            if len(distinct) != len(item.citations) or len(distinct) < minimum:
                raise EvaluationError("invalid_model_output")
            for citation in item.citations:
                source = allowed.get(citation.id)
                if source is None or citation.quote not in source.excerpt:
                    raise EvaluationError("invalid_model_output")
    return output
