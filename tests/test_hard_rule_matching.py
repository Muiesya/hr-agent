import pytest

from hr_agent.evaluation_rules import Evidence, EvaluationError, determine_hard


RULE = {
    "id": 1,
    "description": "Python",
    "rule_config": {
        "matchMode": "context",
        "accept": ["Python"],
        "reject": ["No Python experience"],
        "fields": ["skills", "work", "projects", "response", "verified"],
    },
}


@pytest.mark.parametrize(
    ("field", "excerpt", "expected"),
    [
        ("skills", "Python / Pandas / Docker", "met"),
        ("skills", "Docker, Python, Pandas", "met"),
        ("skills", "Docker、Python、Pandas", "met"),
        ("skills", "ＰＹＴＨＯＮ / Pandas / Docker", "met"),
        ("response", "Python", "met"),
        ("projects", "我在项目中使用 Python 开发了数据处理脚本。", "met"),
        ("work", "负责 Python 服务开发与维护。", "met"),
        ("projects", "I used Python to build a data pipeline.", "met"),
        ("response", "我没有用过 Python", "unmet"),
        ("response", "我没有 Python 项目经验", "unmet"),
        ("response", "我不熟悉Python", "unmet"),
        ("response", "I have never used Python.", "unmet"),
        ("response", "I have no experience with Python.", "unmet"),
        ("response", "I don't have Python experience.", "unmet"),
        ("response", "I don't know Python.", "unmet"),
        ("response", "我未使用过 Python。", "unmet"),
        ("response", "Python 经验不足。", "unmet"),
        ("response", "No Python experience", "unmet"),
        ("response", "Python is not required for this role.", "unknown"),
        ("response", "岗位不要求 Python。", "unknown"),
        ("response", "我没有必要使用 Python。", "unknown"),
        ("response", "我不确定是否用过 Python。", "unknown"),
        ("response", "I am not sure whether I used Python.", "unknown"),
        ("response", "I saw Python in the job description.", "unknown"),
        ("skills", "Pythonista community", "unknown"),
    ],
)
def test_hard_rule_matches_skill_lists_and_conservatively_reads_context(field, excerpt, expected):
    evidence = Evidence(10, field, excerpt, "synthetic")
    assert determine_hard(RULE, [evidence])["result"] == expected



def test_english_no_skill_answer_does_not_depend_on_a_custom_reject_phrase():
    rule = {
        **RULE,
        "rule_config": {**RULE["rule_config"], "reject": []},
    }

    for excerpt in ("No Python experience", "I have no Python experience."):
        result = determine_hard(rule, [Evidence(12, "response", excerpt, "response")])
        assert result["result"] == "unmet"

def test_positive_resume_evidence_and_negative_candidate_answer_are_conflict():
    evidence = [
        Evidence(10, "skills", "Python / Pandas / Docker", "resume"),
        Evidence(11, "response", "我没有用过 Python", "response"),
    ]

    result = determine_hard(RULE, evidence)

    assert result["result"] == "conflict"
    assert {item["id"] for item in result["citations"]} == {10, 11}
    assert {item["relationship"] for item in result["citations"]} == {"supports", "contradicts"}


def test_opposite_claims_inside_one_excerpt_require_manual_review():
    evidence = [
        Evidence(10, "response", "我使用过 Python，但我没有用过 Python。", "response"),
    ]

    result = determine_hard(RULE, evidence)

    assert result["result"] == "conflict"
    assert result["citations"] == [{"id": 10, "relationship": "contradicts"}]


def test_rule_terms_are_normalized_before_duplicate_validation():
    invalid = {
        "id": 1,
        "rule_config": {
            "matchMode": "context",
            "accept": ["Python"],
            "reject": ["ＰＹＴＨＯＮ"],
            "fields": ["skills"],
        },
    }

    with pytest.raises(EvaluationError) as error:
        determine_hard(invalid, [])

    assert error.value.code == "invalid_job_rule"
