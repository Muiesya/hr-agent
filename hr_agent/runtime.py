"""Configuration and local entry points for the intake service."""

import argparse
import os

from .api import create_app
from .auth import TokenCodec
from .evaluation import EvaluationService
from .hr_review import HRReviewService
from .ingest import IntakeService
from .model_gateway import EvaluationGateway
from .routing import RoutingService


def build_service():
    return IntakeService(
        os.environ["HR_AGENT_DSN"],
        os.environ["HR_AGENT_OBJECT_DIR"],
        os.environ["HR_AGENT_IDENTITY_KEY"].encode(),
    )


def application():
    intake = build_service()
    return create_app(intake, TokenCodec(os.environ["HR_AGENT_INTAKE_SIGNING_KEY"].encode()),
                      build_evaluation(intake), RoutingService(intake), HRReviewService(intake))


def build_evaluation(intake):
    return EvaluationService(intake, EvaluationGateway(
        os.environ.get("HR_AGENT_MODEL_GATEWAY_URL"),
        os.environ.get("HR_AGENT_MODEL_GATEWAY_TOKEN"),
        os.environ.get("HR_AGENT_MODEL_VERSION"),
    ))


def worker():
    parser = argparse.ArgumentParser(description="Process a limited page of queued intake batches")
    parser.add_argument("--org", required=True, type=int)
    parser.add_argument("--batch", type=int)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--evaluate", action="store_true")
    modes.add_argument("--route", action="store_true")
    args = parser.parse_args()
    if args.org < 1 or (args.batch is not None and args.batch < 1):
        parser.error("organization and batch IDs must be positive")
    service = build_service()
    if args.route:
        routing = RoutingService(service)
        for run_id in ([args.batch] if args.batch else routing.queued(args.org)):
            routing.route_run(args.org, run_id)
        return
    if args.evaluate:
        evaluation = build_evaluation(service)
        for run_id in ([args.batch] if args.batch else evaluation.queued(args.org)):
            evaluation.process(args.org, run_id)
        return
    batch_ids = [args.batch] if args.batch else service.queued_batches(args.org)
    for batch_id in batch_ids:
        service.process_batch(args.org, batch_id)


if __name__ == "__main__":
    worker()
