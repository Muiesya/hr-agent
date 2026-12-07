from pathlib import Path

from hr_agent.benchmark import run_benchmark


def test_fixed_baseline_is_green_and_identifies_a_changed_expectation():
    dataset = Path(__file__).resolve().parent / "fixtures" / "screening-baseline.json"
    report = run_benchmark(dataset)
    assert len(report["cases"]) == 19
    assert report["metrics"]["routingAccuracy"] == 1.0
    assert report["metrics"]["hardConditionAccuracy"] == 1.0
    assert report["metrics"]["missingMisclassifiedAsUnmet"] == 0
    assert report["metrics"]["acceptedInvalidModelOutputs"] == 0
    assert report["failures"] == []

    altered = run_benchmark(dataset, route_overrides={"known-missing": "manual_review"})
    assert altered["failures"] == ["known-missing"]
