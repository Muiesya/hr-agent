"""Reproducible synthetic baseline for evidence validation and deterministic routing."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Annotated, Literal

from pydantic import Field

from .evaluation_rules import Evidence, EvaluationError, Shape, determine_hard, validate_model
from .model_gateway import PROMPT_VERSION, hard_rule_version
from .routing import VERSION as ROUTING_VERSION
from .routing import decide_route

BASELINE_REQUIREMENT = {
    "id": 1, "kind": "required", "description": "Python",
    "rule_config": {"accept": ["Python"], "reject": ["No Python experience"], "fields": ["skills", "response"]},
}

HardConclusion = Literal["met", "unmet", "unknown", "conflict"]
RoutingConclusion = Literal["hr_review", "needs_info", "manual_review"]
ElapsedMs = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class PilotCase(Shape):
    id: str = Field(min_length=1)
    manualElapsedMs: ElapsedMs
    agentElapsedMs: ElapsedMs
    manualHard: HardConclusion
    agentHard: HardConclusion
    manualRoute: RoutingConclusion
    agentRoute: RoutingConclusion


class PilotDataset(Shape):
    datasetVersion: str = Field(min_length=1)
    cases: list[PilotCase] = Field(min_length=1)


def run_case(case, expected_route):
    started = perf_counter_ns()
    evidence = {row["id"]: Evidence(**row) for row in case["evidence"]}
    requirement = {**BASELINE_REQUIREMENT, "rule_config": case.get("rule_config", BASELINE_REQUIREMENT["rule_config"])}
    conclusion = determine_hard(requirement, evidence.values())
    valid = True
    route = None
    try:
        evaluated = validate_model(case["model"], [], [1], evidence)
        routed = decide_route(
            [{**requirement, "result": conclusion["result"],
              "evidence_ids": [item["id"] for item in conclusion["citations"]]}],
            [{"status": item.status, "evidence_ids": [citation.id for citation in item.citations]}
             for item in evaluated.dimensions],
        )
        route = routed.route
    except EvaluationError:
        valid = False
    return {
        "id": case["id"], "expectedHard": case["hard"], "hard": conclusion["result"],
        "expectedRoute": expected_route, "route": route, "expectedModelValid": case["modelValid"], "modelValid": valid,
        "pass": conclusion["result"] == case["hard"] and valid == case["modelValid"] and route == expected_route,
        "elapsedMs": round((perf_counter_ns() - started) / 1_000_000, 4),
    }


def run_benchmark(dataset, route_overrides=None):
    fixtures = json.loads(Path(dataset).read_text(encoding="utf-8"))
    cases = [run_case(case, (route_overrides or {}).get(case["id"], case["route"])) for case in fixtures["cases"]]
    routed = [case for case in cases if case["expectedRoute"] is not None]
    if not cases or not routed:
        raise ValueError("baseline requires nonempty accuracy denominators")
    return {
        "datasetVersion": fixtures["datasetVersion"], "rubricVersion": fixtures["rubricVersion"],
        "modelVersion": fixtures["modelVersion"], "promptVersion": PROMPT_VERSION,
        "ruleVersion": hard_rule_version(case.get("rule_config") for case in fixtures["cases"]),
        "routingVersion": ROUTING_VERSION,
        "metrics": {
            "routingAccuracy": sum(case["route"] == case["expectedRoute"] for case in routed) / len(routed),
            "routingCases": len(routed),
            "hardConditionAccuracy": sum(case["hard"] == case["expectedHard"] for case in cases) / len(cases),
            "hardConditionCases": len(cases),
            "missingMisclassifiedAsUnmet": sum(case["expectedHard"] == "unknown" and case["hard"] == "unmet" for case in cases),
            "acceptedInvalidModelOutputs": sum(not case["expectedModelValid"] and case["modelValid"] for case in cases),
            "ruleAndValidationMedianMs": round(median(case["elapsedMs"] for case in cases), 4),
        },
        "cases": cases, "failures": [case["id"] for case in cases if not case["pass"]],
    }


def run_pilot_comparison(dataset):
    fixtures = PilotDataset.model_validate_json(Path(dataset).read_bytes())
    if len({case.id for case in fixtures.cases}) != len(fixtures.cases):
        raise ValueError("pilot sample IDs must be unique")
    cases = [{**case.model_dump(), "hardAgreement": case.manualHard == case.agentHard,
              "routingAgreement": case.manualRoute == case.agentRoute,
              "missingMisclassifiedAsUnmet": case.manualHard == "unknown" and case.agentHard == "unmet"}
             for case in fixtures.cases]
    by_manual_hard = {}
    for state in ("met", "unmet", "unknown", "conflict"):
        group = [case for case in cases if case["manualHard"] == state]
        total = len(group)
        by_manual_hard[state] = {
            "samples": total,
            "hardConditionAgreement": sum(case["hardAgreement"] for case in group) / total if total else None,
            "routingAgreement": sum(case["routingAgreement"] for case in group) / total if total else None,
            "missingMisclassifiedAsUnmet": sum(case["missingMisclassifiedAsUnmet"] for case in group),
        }
    return {
        "datasetVersion": fixtures.datasetVersion,
        "byManualHard": by_manual_hard,
        "metrics": {
            "samples": len(cases),
            "manualMedianMs": median(case.manualElapsedMs for case in fixtures.cases),
            "agentMedianMs": median(case.agentElapsedMs for case in fixtures.cases),
            "hardConditionAgreement": sum(case["hardAgreement"] for case in cases) / len(cases),
            "routingAgreement": sum(case["routingAgreement"] for case in cases) / len(cases),
            "missingMisclassifiedAsUnmet": sum(case["missingMisclassifiedAsUnmet"] for case in cases),
        },
        "cases": cases,
        "differences": [case for case in cases if not (case["hardAgreement"] and case["routingAgreement"])],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, nargs="?")
    parser.add_argument("--pilot-compare", type=Path, metavar="FILE")
    parser.add_argument("--strict", action="store_true", help="fail pilot comparison on any disagreement")
    args = parser.parse_args(argv)
    if args.strict and args.pilot_compare is None:
        parser.error("--strict requires --pilot-compare")
    if (args.dataset is None) == (args.pilot_compare is None):
        parser.error("supply either a baseline dataset or --pilot-compare FILE")
    if args.pilot_compare is not None:
        try:
            report = run_pilot_comparison(args.pilot_compare)
        except (OSError, ValueError):
            parser.exit(2, "Invalid pilot comparison dataset. Check the format and unique sample IDs.\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(args.strict and bool(report["differences"]))
    report = run_benchmark(args.dataset)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
