from pathlib import Path

from hr_agent.benchmark import run_benchmark


def test_fixed_baseline_is_green_and_identifies_a_changed_expectation():
    dataset = Path(__file__).resolve().parent / "fixtures" / "screening-baseline.json"
    report = run_benchmark(dataset)
    assert len(report["cases"]) == 11
    assert {case["id"]: case["hard"] for case in report["cases"][7:]} == {
        "token-multi-skill": "met", "token-js-boundary": "unknown",
        "token-same-excerpt-conflict": "conflict", "token-missing": "unknown",
    }
    assert report["metrics"]["routingAccuracy"] == 1.0
    assert report["metrics"]["hardConditionAccuracy"] == 1.0
    assert report["metrics"]["missingMisclassifiedAsUnmet"] == 0
    assert report["metrics"]["acceptedInvalidModelOutputs"] == 0
    assert report["failures"] == []

    altered = run_benchmark(dataset, route_overrides={"known-missing": "manual_review"})
    assert altered["failures"] == ["known-missing"]
