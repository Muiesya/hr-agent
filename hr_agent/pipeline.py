"""Tenant-scoped wakeups. Durable work and leases live in PostgreSQL."""

import logging
import threading
from collections import deque
from time import monotonic

from .screening import ScreeningRunner

logger = logging.getLogger(__name__)


class AutoPipeline:
    def __init__(self, intake, evaluation, routing, *, poll_seconds=5, bootstrap_orgs=()):
        if not 1 <= poll_seconds <= 60:
            raise ValueError("HR_AGENT_AUTO_PIPELINE_POLL_SECONDS must be 1..60")
        self.runner = ScreeningRunner(intake, evaluation, routing)
        self.poll_seconds = poll_seconds
        self._active = set(bootstrap_orgs)
        self._queue = deque(maxlen=256)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="auto-screening", daemon=True)
            self._thread.start()

    def stop(self, timeout=5):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
            if self._thread.is_alive():
                logger.warning("Screening still finishing in-flight work")

    def enqueue(self, org_id, batch_id=None):
        # Coalesce by tenant. A full queue only delays wakeups until the next poll.
        with self._lock:
            self._active.add(org_id)
            if org_id not in self._queue:
                self._queue.append(org_id)
            self._wake.set()

    def _run(self):
        deadline = 0
        while not self._stop.is_set():
            self._wake.wait(max(0, deadline - monotonic()))
            with self._lock:
                self._wake.clear()
                if monotonic() >= deadline:
                    orgs = sorted(self._active)
                    deadline = monotonic() + self.poll_seconds
                else:
                    orgs = list(self._queue)
                self._queue.clear()
            for org_id in orgs:
                if self._stop.is_set():
                    return
                try:
                    self._advance(org_id)
                except Exception:
                    logger.exception("Screening poll failed for org %s", org_id)

    def _advance(self, org_id):
        intake = self.runner.intake
        for batch in intake.queued_batches(org_id):
            if self._stop.is_set():
                return
            try:
                intake.process_batch(org_id, batch)
            except Exception:
                logger.exception("Intake failed for org %s batch %s", org_id, batch)
        if self._stop.is_set():
            return
        self.runner.schedule(org_id)
        for _ in range(2):
            if self._stop.is_set():
                return
            self.runner.sweep(org_id)
        self._manual_runs(org_id)

    def _manual_runs(self, org_id):
        # Never bypass task pause/cancel or step backoff for screen-owned runs.
        # Include completed runs to recover a crash between processing and routing.
        with self.runner.intake.transaction(org_id) as conn:
            rows = conn.execute(
                """SELECT e.id,e.status FROM recruitment.evaluation_runs e
                   JOIN recruitment.applications a ON (a.org_id,a.id)=(e.org_id,e.application_id)
                   WHERE e.org_id=%s AND a.withdrawn_at IS NULL AND e.run_key NOT LIKE 'screen:%%' AND (
                     (e.status='pending' AND (e.retry_after IS NULL OR e.retry_after<=now())
                       AND (e.leased_until IS NULL OR e.leased_until<=now()))
                     OR (e.status='complete'
                       AND NOT EXISTS (SELECT 1 FROM recruitment.routing_decisions d
                         WHERE d.org_id=e.org_id AND d.run_id=e.id)
                       AND NOT EXISTS (SELECT 1 FROM recruitment.evaluation_runs newer
                         WHERE newer.org_id=e.org_id AND newer.application_id=e.application_id
                           AND newer.status='complete' AND newer.id>e.id)))
                   ORDER BY e.id LIMIT 25""", (org_id,),
            ).fetchall()
        for row in rows:
            if self._stop.is_set():
                return
            try:
                if row["status"] == "pending":
                    self.runner.evaluation.process(org_id, row["id"])
                self.runner.routing.route_run(org_id, row["id"])
            except Exception:
                logger.exception("Manual evaluation failed for org %s run %s", org_id, row["id"])
