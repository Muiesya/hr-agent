"""Deterministic hard-condition rules and validation of model judgment."""

import re
import unicodedata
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


_CLAUSE_BREAK = re.compile(r"[。！？.!?;；\n\r]")
_ZH_NEGATIVE_BEFORE = re.compile(
    r"(?:从来没有|从未|没有|没|未曾|未|不曾|不会|不懂|不熟悉|不擅长|不具备|不掌握|缺乏|缺少|尚未|未能|无法|不能)"
    r"(?:\s*(?:实际|真正|任何|相关|项目|工作)?\s*"
    r"(?:使用过|使用了|使用|用过|用|接触过|接触|掌握|具备|熟悉|相关经验|项目经验|工作经验|经验|技能|能力)?\s*)$"
)
_ZH_NEGATIVE_AFTER = re.compile(
    r"^\s*(?:经验不足|技能不足|能力不足|没有|没|未曾|未|不会|不熟悉|不具备|缺乏|缺少)"
    r"(?:\s*(?:使用过|使用|用过|用|相关经验|项目经验|工作经验|经验不足|经验|技能|能力)?\s*)"
)
_EN_NEGATIVE_BEFORE = re.compile(
    r"(?:\bno\s+(?:(?:prior|practical|professional|relevant)\s+)?"
    r"(?:experience|knowledge|skills?|background)\s+(?:with|in)\s*"
    r"|\b(?:never|cannot|can't|unable\s+to)\s+(?:have\s+used|use|used|work\s+with|know|apply|develop\s+with)\s*"
    r"|\b(?:did|do|does|have|has|had)\s+(?:not|n't)\s+(?:have|use|used|know|work\s+with)\s*"
    r"|\b(?:don't|doesn't|didn't|haven't|hasn't|hadn't)\s+(?:have|use|used|know|work\s+with)\s*|\bnot\s+(?:familiar|proficient|experienced)\s+(?:with|in)\s*"
    r"|\bnot\s+(?:used|use|using)\s*"
    r"|\bno\s*$"
    r"|\b(?:lack|lacks|lacking)\s+(?:(?:any|prior)\s+)?"
    r"(?:experience|knowledge|skills?)\s+(?:with|in)\s*"
    r"|\b(?:lack|lacks|lacking)\s*)$",
    re.IGNORECASE,
)
_EN_UNCERTAIN_BEFORE = re.compile(
    r"(?:\bnot\s+sure|\bunsure|\buncertain|\bnot\s+certain|"
    r"\bcan't\s+recall|\bcannot\s+recall|\bdo\s+not\s+remember|\bdon't\s+remember)"
    r"[^.!?;；。！？\n]{0,24}$",
    re.IGNORECASE,
)
_ZH_NON_REQUIREMENT = re.compile(
    r"(?:不要求|不需要|无需|没有必要|非必需|不是必须)[^。！？.!?;；\n]{0,12}$"
)
_EN_NON_REQUIREMENT_BEFORE = re.compile(
    r"(?:\bnot\s+required|\bnot\s+necessary|\bnot\s+a\s+requirement|\boptional)"
    r"[^.!?;；。！？\n]{0,24}$",
    re.IGNORECASE,
)
_EN_NON_REQUIREMENT_AFTER = re.compile(
    r"^\s*(?:(?:is|was)\s+)?(?:not\s+required|not\s+necessary|not\s+a\s+requirement|isn't\s+required|isn't\s+necessary)",
    re.IGNORECASE,
)
_ZH_UNCERTAIN_BEFORE = re.compile(
    r"(?:不确定|不清楚|记不清|不记得|无法确认)[^。！？.!?;；\n]{0,12}$"
)
_ZH_POSITIVE_BEFORE = re.compile(
    r"(?:使用过|使用了|使用|用过|用|掌握|熟悉|擅长|具备|负责|参与|开发|实现|构建|编写|维护|部署|完成|基于|采用|实践|做过|能够|可以|会|会使用|会用|熟练使用|熟练掌握|有|拥有|have|has)\s*$"
)
_ZH_POSITIVE_AFTER = re.compile(
    r"^\s*(?:开发|编程|程序|项目经验|工作经验|开发经验|相关经验|经验|技能|技术栈|工程师)"
)
_EN_POSITIVE_BEFORE = re.compile(
    r"\b(?:used|use|using|built|developed|implemented|created|wrote|maintained|deployed|"
    r"worked\s+with|experience\s+with|proficient\s+in|familiar\s+with|skilled\s+in|"
    r"know|knows|can\s+use|able\s+to\s+use|have\s+used|has\s+used)\s*$",
    re.IGNORECASE,
)
_EN_POSITIVE_AFTER = re.compile(
    r"^\s*(?:developer|development|programming|programmer|skills?|experience|engineer)\b",
    re.IGNORECASE,
)


def _normalize(value):
    """Normalize width, case and whitespace without erasing meaningful punctuation."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _find_phrase_spans(text, phrase):
    """Find a phrase without matching it as a substring of a longer ASCII identifier."""
    if not phrase:
        return []
    pattern = re.compile(r"(?<![a-z0-9_])" + re.escape(phrase) + r"(?![a-z0-9_])")
    return list(pattern.finditer(text))


def _context_before(text, start):
    prefix = text[max(0, start - 64):start]
    return _CLAUSE_BREAK.split(prefix)[-1]


def _context_after(text, end):
    suffix = text[end:end + 48]
    return _CLAUSE_BREAK.split(suffix)[0]


def _is_non_requirement_context(text, start, end):
    before = _context_before(text, start)
    after = _context_after(text, end)
    return bool(
        _ZH_NON_REQUIREMENT.search(before)
        or _EN_NON_REQUIREMENT_BEFORE.search(before)
        or _EN_NON_REQUIREMENT_AFTER.match(after)
    )


def _is_uncertain(text, start):
    prefix = _context_before(text, start)
    return bool(_ZH_UNCERTAIN_BEFORE.search(prefix) or _EN_UNCERTAIN_BEFORE.search(prefix))


def _is_negated(text, start, end):
    before = _context_before(text, start)
    after = _context_after(text, end)
    return bool(
        _ZH_NEGATIVE_BEFORE.search(before)
        or _ZH_NEGATIVE_AFTER.match(after)
        or _EN_NEGATIVE_BEFORE.search(before)
    )


def _has_positive_context(text, phrase, start, end, field):
    if field in {"skills", "verified"} or text.strip() == phrase:
        return True
    before = _context_before(text, start)
    after = _context_after(text, end)
    return bool(
        _ZH_POSITIVE_BEFORE.search(before)
        or _ZH_POSITIVE_AFTER.match(after)
        or _EN_POSITIVE_BEFORE.search(before)
        or _EN_POSITIVE_AFTER.match(after)
    )


def determine_hard(requirement, evidence):
    config = requirement.get("rule_config")
    if not config:
        return {"result": "unknown", "reason": "no_published_deterministic_rule", "citations": []}
    try:
        rule = HardRule.model_validate(config)
    except ValidationError as error:
        raise EvaluationError("invalid_job_rule") from error

    accepts = {_normalize(text) for text in rule.accept}
    rejects = {_normalize(text) for text in rule.reject}
    if accepts & rejects:
        raise EvaluationError("invalid_job_rule")

    citations = []
    supported = set()
    contradicted = set()
    mixed_evidence = False

    for item in evidence:
        if item.field not in rule.fields:
            continue
        value = _normalize(item.excerpt)
        if not value:
            continue

        reject_spans = [
            span
            for phrase in rejects
            for span in _find_phrase_spans(value, phrase)
        ]
        has_positive = False
        has_negative = bool(reject_spans)

        for phrase in accepts:
            for span in _find_phrase_spans(value, phrase):
                covered_by_reject = any(
                    reject.start() < span.end() and span.start() < reject.end()
                    for reject in reject_spans
                )
                if covered_by_reject:
                    has_negative = True
                    continue
                if _is_non_requirement_context(value, span.start(), span.end()):
                    continue
                if _is_uncertain(value, span.start()):
                    continue
                if _is_negated(value, span.start(), span.end()):
                    has_negative = True
                    continue
                if _has_positive_context(value, phrase, span.start(), span.end(), item.field):
                    has_positive = True

        if has_positive and has_negative:
            mixed_evidence = True
            contradicted.add(item.id)
            citations.append({"id": item.id, "relationship": "contradicts"})
        elif has_positive:
            supported.add(item.id)
            citations.append({"id": item.id, "relationship": "supports"})
        elif has_negative:
            contradicted.add(item.id)
            citations.append({"id": item.id, "relationship": "contradicts"})

    if mixed_evidence or (supported and contradicted):
        result, reason = "conflict", (
            "positive_and_negative_claims_within_same_evidence"
            if mixed_evidence else "both_explicit_outcomes_are_supported"
        )
    elif supported:
        result, reason = "met", "published_rule_supports_evidence"
    elif contradicted:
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
