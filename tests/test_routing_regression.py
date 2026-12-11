import pytest

from hr_agent.evaluation_rules import Evidence, determine_hard


CASES = [
    pytest.param('Python', [('response', 'No experience with Python')], [], 'unmet', id='case-1'),
    pytest.param('Python', [('response', "I don't have any Python experience")], [], 'unmet', id='english-any-negation'),
    pytest.param('Python', [('response', 'I have never used Python.')], [], 'unmet', id='case-3'),
    pytest.param('Python', [('response', "I don't know Python.")], [], 'unmet', id='case-4'),
    pytest.param('Python', [('response', 'I have no Python experience.')], [], 'unmet', id='case-5'),
    pytest.param('Python', [('response', '我没有用过 Python')], [], 'unmet', id='case-6'),
    pytest.param('Python', [('response', 'none')], [], 'unknown', id='case-7'),
    pytest.param('Python', [('response', 'n/a')], [], 'unknown', id='case-8'),
    pytest.param('Python', [('response', '')], [], 'unknown', id='case-9'),
    pytest.param('Python', [], [], 'unknown', id='case-10'),
    pytest.param('Python', [('skills', '熟悉 Python、PostgreSQL、Docker')], [], 'met', id='case-11'),
    pytest.param('Docker', [('skills', '熟悉 Python、PostgreSQL、Docker')], [], 'met', id='case-12'),
    pytest.param('Go', [('skills', 'Google')], [], 'unknown', id='case-13'),
    pytest.param('Go', [('skills', 'Django')], [], 'unknown', id='case-14'),
    pytest.param('Java', [('skills', 'JavaScript')], [], 'unknown', id='case-15'),
    pytest.param('C', [('skills', 'C++ / C#')], [], 'unknown', id='c-vs-cpp-and-csharp'),
    pytest.param('C++', [('skills', 'C++17')], [], 'unknown', id='case-17'),
    pytest.param('C++', [('skills', 'C++ / Ruby')], [], 'met', id='case-18'),
    pytest.param('C#', [('skills', 'C# / Ruby')], [], 'met', id='case-19'),
    pytest.param('Node', [('skills', 'Node.js / Docker')], [], 'unknown', id='node-vs-nodejs'),
    pytest.param('Node.js', [('skills', 'Node.js / Docker')], [], 'met', id='case-21'),
    pytest.param('Node.js', [('skills', 'Node.js')], [], 'met', id='case-22'),
    pytest.param('Python', [('skills', 'Python')], [], 'met', id='case-23'),
    pytest.param('Python', [('skills', 'Rust')], [], 'unknown', id='case-24'),
    pytest.param('Python', [('response', 'I saw Python in the job description.')], [], 'unknown', id='case-25'),
    pytest.param('Python', [('response', 'Python is not required for this role.')], [], 'unknown', id='case-26'),
    pytest.param('Python', [('skills', 'Python'), ('response', 'No Python experience')], ['No Python experience'], 'conflict', id='case-27'),
    pytest.param('Python', [('skills', 'Python | No Python experience')], ['No Python experience'], 'conflict', id='case-28'),
    pytest.param('Python', [('response', 'No Python experience')], ['No Python experience'], 'unmet', id='case-29'),
    pytest.param('Python', [('response', '我使用过 Python，但我没有用过 Python。')], [], 'conflict', id='case-30'),
    pytest.param('Python', [('education', 'Python')], [], 'unknown', id='case-31'),
    pytest.param('Python', [('skills', 'Rust only')], ['Rust only'], 'unmet', id='case-32'),
]


@pytest.mark.parametrize(("term", "rows", "reject", "expected"), CASES)
def test_context_routing_regression(term, rows, reject, expected):
    rule = {"rule_config": {"matchMode": "context", "accept": [term], "reject": reject,
                            "fields": ["skills", "response", "projects", "work", "verified"]}}
    evidence = [Evidence(i, field, excerpt, "synthetic") for i, (field, excerpt) in enumerate(rows, 1)]
    result = determine_hard(rule, evidence)
    assert result["result"] == expected
    if expected == "conflict":
        assert {citation["id"] for citation in result["citations"]} == {item.id for item in evidence}
        assert len(result["citations"]) == len(evidence)
