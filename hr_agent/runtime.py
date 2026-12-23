"""Configuration and local entry points for the intake service."""

import argparse
import os

from .admin import AdminService
from .api import create_app
from .auth import TokenCodec
from .communication import CommunicationService
from .erasure import ErasureService
from .evaluation import EvaluationService
from .hr_review import HRReviewService
from .ingest import IntakeService
from .jobs import JobService
from .mail_gateway import build_mail_gateway
from .model_gateway import EvaluationGateway
from .pipeline import AutoPipeline
from .routing import RoutingService
from .screening import ScreeningRunner
from .sessions import SessionService


def build_service():
    return IntakeService(
        os.environ["HR_AGENT_DSN"],
        os.environ["HR_AGENT_OBJECT_DIR"],
        os.environ["HR_AGENT_IDENTITY_KEY"].encode(),
    )


def build_sessions(intake, tokens):
    def flag(name, default):
        value = os.getenv(name, default)
        if value not in ("0", "1"):
            raise ValueError(f"{name} must be 0 or 1")
        return value == "1"

    if flag("HR_AGENT_SESSION_AUTH", "0"):
        ttl = os.getenv("HR_AGENT_SESSION_TTL_SECONDS", "28800")
        if not ttl.isascii() or not ttl.isdecimal() or len(ttl) > 5:
            raise ValueError("HR_AGENT_SESSION_TTL_SECONDS must be 1..86400")
        return SessionService(intake, tokens, int(ttl), flag("HR_AGENT_SESSION_COOKIE_SECURE", "1"))


def application(*, aigc=None):
    intake = build_service()
    tokens = TokenCodec(os.environ["HR_AGENT_INTAKE_SIGNING_KEY"].encode())
    jobs = JobService(intake, tokens, os.getenv("HR_AGENT_PRIVACY_VERSION", "pilot-v1"),
                      os.getenv("HR_AGENT_PRIVACY_NOTICE"))
    admin = AdminService(os.environ.get("HR_AGENT_ADMIN_RUNTIME_DSN") or intake.dsn)
    evaluation, routing = build_evaluation(intake), RoutingService(intake)
    pipeline = None
    if os.getenv("HR_AGENT_AUTO_PIPELINE", "0") == "1" and evaluation and routing:
        raw = os.getenv("HR_AGENT_AUTO_PIPELINE_ORGS", "").strip()
        orgs = [part.strip() for part in raw.split(",")] if raw else []
        if any(not org.isascii() or not org.isdecimal() or not 0 < int(org) < 2**63 for org in orgs):
            raise ValueError("HR_AGENT_AUTO_PIPELINE_ORGS requires comma-separated positive IDs")
        poll = os.getenv("HR_AGENT_AUTO_PIPELINE_POLL_SECONDS", "5").strip()
        if not poll.isascii() or not poll.isdecimal():
            raise ValueError("HR_AGENT_AUTO_PIPELINE_POLL_SECONDS must be 1..60")
        pipeline = AutoPipeline(intake, evaluation, routing, poll_seconds=int(poll), bootstrap_orgs=map(int, orgs))
    return create_app(intake, tokens, evaluation, routing, HRReviewService(intake),
                      build_mail(intake), jobs, erasure=ErasureService(intake), admin=admin, auto_pipeline=pipeline,
                      sessions=build_sessions(intake, tokens), aigc=aigc)


def build_mail(intake):
    return CommunicationService(
        intake, build_mail_gateway(os.getenv("HR_AGENT_MAIL_GATEWAY_URL"), os.getenv("HR_AGENT_MAIL_GATEWAY_TOKEN"),
                                   provider=os.getenv("HR_AGENT_MAIL_PROVIDER", "gateway")),
        os.environ.get("HR_AGENT_MAIL_WEBHOOK_SECRET", "").encode(),
    )


def build_evaluation(intake):
    return EvaluationService(intake, EvaluationGateway(
        os.environ.get("HR_AGENT_MODEL_GATEWAY_URL"),
        os.environ.get("HR_AGENT_MODEL_GATEWAY_TOKEN"),
        os.environ.get("HR_AGENT_MODEL_VERSION"),
        provider=os.environ.get("HR_AGENT_MODEL_PROVIDER", "gateway"),
        response_format=os.environ.get("HR_AGENT_MODEL_RESPONSE_FORMAT", "json_schema"),
    ))


def worker():
    parser = argparse.ArgumentParser(description="Process a limited page of queued intake batches")
    parser.add_argument("--org", required=True, type=int)
    parser.add_argument("--batch", type=int)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--evaluate", action="store_true")
    modes.add_argument("--route", action="store_true")
    modes.add_argument("--agent", action="store_true")
    args = parser.parse_args()
    if args.org < 1 or (args.batch is not None and args.batch < 1):
        parser.error("organization and batch IDs must be positive")
    service = build_service()
    if args.agent:
        for batch_id in service.queued_batches(args.org):
            service.process_batch(args.org, batch_id)
        screening = ScreeningRunner(service, build_evaluation(service), RoutingService(service))
        screening.schedule(args.org)
        screening.sweep(args.org)
        mail = build_mail(service)
        mail.prepare_first_drafts(args.org)
        mail.prepare_followups(args.org)
        mail.tick(args.org)
        return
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
