"""Configuration and local entry points for the intake service."""

import argparse
import os

from .api import create_app
from .auth import TokenCodec
from .ingest import IntakeService


def build_service():
    return IntakeService(
        os.environ["HR_AGENT_DSN"],
        os.environ["HR_AGENT_OBJECT_DIR"],
        os.environ["HR_AGENT_IDENTITY_KEY"].encode(),
    )


def application():
    return create_app(build_service(), TokenCodec(os.environ["HR_AGENT_INTAKE_SIGNING_KEY"].encode()))


def worker():
    parser = argparse.ArgumentParser(description="Process a limited page of queued intake batches")
    parser.add_argument("--org", required=True, type=int)
    parser.add_argument("--batch", type=int)
    args = parser.parse_args()
    if args.org < 1 or (args.batch is not None and args.batch < 1):
        parser.error("organization and batch IDs must be positive")
    service = build_service()
    batch_ids = [args.batch] if args.batch else service.queued_batches(args.org)
    for batch_id in batch_ids:
        service.process_batch(args.org, batch_id)


if __name__ == "__main__":
    worker()
