"""Durable, allowlisted screening orchestration."""

import uuid

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .ingest import IntakeError

MAX_ATTEMPTS = 3


class ScreeningInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    jobVersion: int = Field(ge=1)
    resumeId: int = Field(ge=0)
    responseId: int = Field(ge=0)


class ScreeningRunner:
    def __init__(self, intake, evaluation, routing):
        self.intake = intake
        self.evaluation = evaluation
        self.routing = routing

    def schedule(self, org_id):
        with self.intake.transaction(org_id) as conn:
            conn.execute(
                """INSERT INTO recruitment.agent_tasks(org_id,application_id,task_key,kind,status,input_payload)
                   SELECT a.org_id,a.id,k.value,'screen','queued',jsonb_build_object(
                     'jobVersion',v.version,'resumeId',coalesce(d.resume_id,0),'responseId',coalesce(q.response_id,0))
                   FROM recruitment.applications a
                   JOIN recruitment.jobs j ON (j.org_id,j.id)=(a.org_id,a.job_id)
                   JOIN recruitment.candidates c ON (c.org_id,c.id)=(a.org_id,a.candidate_id)
                   JOIN LATERAL (
                     SELECT version FROM recruitment.job_versions WHERE org_id=a.org_id AND job_id=a.job_id
                       AND published_at IS NOT NULL ORDER BY version DESC LIMIT 1
                   ) v ON true
                   LEFT JOIN LATERAL (
                     SELECT max(ar.resume_id) AS resume_id FROM recruitment.application_resumes ar
                     JOIN recruitment.candidate_processing_records p ON (p.org_id,p.resume_id)=(ar.org_id,ar.resume_id)
                     WHERE ar.org_id=a.org_id AND ar.application_id=a.id AND p.status='complete'
                   ) d ON true
                   LEFT JOIN LATERAL (
                     SELECT max(id) AS response_id FROM recruitment.verification_responses WHERE org_id=a.org_id AND application_id=a.id
                   ) q ON true
                   LEFT JOIN LATERAL (
                     SELECT decision FROM recruitment.application_decisions WHERE org_id=a.org_id
                       AND application_id=a.id ORDER BY id DESC LIMIT 1
                   ) disposition ON true
                   CROSS JOIN LATERAL (
                     SELECT format('screen:%%s:%%s:%%s',v.version,COALESCE(d.resume_id,0),COALESCE(q.response_id,0)) AS value
                   ) k
                   WHERE a.org_id=%s AND j.status='open' AND a.withdrawn_at IS NULL AND c.canonical_candidate_id IS NULL
                     AND (disposition.decision IS NULL OR disposition.decision='hold')
                     AND (d.resume_id IS NOT NULL OR q.response_id IS NOT NULL)
                     AND NOT EXISTS (SELECT 1 FROM recruitment.agent_tasks t
                       WHERE (t.org_id,t.application_id,t.task_key)=(a.org_id,a.id,k.value))
                     AND NOT EXISTS (SELECT 1 FROM recruitment.intake_files f WHERE f.org_id=a.org_id AND f.application_id=a.id
                       AND f.error_code IN ('identity_conflict','possible_duplicate') AND NOT EXISTS (
                         SELECT 1 FROM recruitment.candidate_merge_events m WHERE m.org_id=a.org_id AND
                           a.candidate_id IN (m.source_candidate_id,m.target_candidate_id)))
                   ORDER BY a.id LIMIT 25 ON CONFLICT (org_id,application_id,task_key) DO NOTHING""", (org_id,),
            )

    def claim(self, org_id, task_id):
        with self.intake.transaction(org_id) as conn:
            task = conn.execute(
                """SELECT * FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s AND kind='screen'
                   AND status IN ('queued','running') AND (leased_until IS NULL OR leased_until<=now())
                   AND (retry_after IS NULL OR retry_after<=now()) FOR UPDATE""", (org_id, task_id),
            ).fetchone()
            if not task:
                return None
            conn.execute(
                """UPDATE recruitment.agent_task_steps SET status='failed',error_code='worker_interrupted',finished_at=now()
                   WHERE org_id=%s AND task_id=%s AND status='running'""", (org_id, task_id),
            )
            evaluated = conn.execute(
                """SELECT output_ref FROM recruitment.agent_task_steps WHERE org_id=%s AND task_id=%s
                   AND step_key='evaluate' AND status='succeeded' ORDER BY attempt DESC LIMIT 1""", (org_id, task_id),
            ).fetchone()
            operation = "route" if evaluated else "evaluate"
            attempt = conn.execute(
                """SELECT COALESCE(max(attempt),0)+1 AS attempt FROM recruitment.agent_task_steps
                   WHERE org_id=%s AND task_id=%s AND step_key=%s""", (org_id, task_id, operation),
            ).fetchone()["attempt"]
            if attempt > MAX_ATTEMPTS:
                self.update(conn, org_id, task_id, "failed", "attempt_limit", None)
                return None
            lease = uuid.uuid4()
            conn.execute(
                """UPDATE recruitment.agent_tasks SET status='running',generation=generation+1,lease_id=%s,
                   leased_until=now()+interval '120 seconds',retry_after=NULL,error_code=NULL WHERE org_id=%s AND id=%s""",
                (lease, org_id, task_id),
            )
            conn.execute(
                """INSERT INTO recruitment.agent_task_steps(org_id,task_id,step_key,attempt,status,idempotency_key,operation,started_at)
                   VALUES (%s,%s,%s,%s,'running',%s,%s,now())""",
                (org_id, task_id, operation, attempt, f"{org_id}:screen:{task_id}:{operation}", operation),
            )
            return task, operation, attempt, lease, evaluated["output_ref"] if evaluated else None

    def execute(self, org_id, task, operation, run_reference):
        try:
            params = ScreeningInput.model_validate(task["input_payload"])
        except ValidationError:
            return None, "invalid_tool_input", False
        if operation == "evaluate":
            try:
                run = self.evaluation.create_from_task(org_id, task["application_id"], params.jobVersion, task["id"])
            except IntakeError as error:
                return None, error.code, False
            self.evaluation.process(org_id, run)
            with self.intake.transaction(org_id) as conn:
                state = conn.execute(
                    "SELECT status,error_code FROM recruitment.evaluation_runs WHERE org_id=%s AND id=%s", (org_id, run),
                ).fetchone()
            if state["status"] != "complete":
                return str(run), state["error_code"] or "evaluation_pending", state["status"] == "pending"
            return str(run), None, False
        if run_reference is None or not run_reference.isascii() or not run_reference.isdigit():
            return None, "invalid_tool_input", False
        decision = self.routing.route_run(org_id, int(run_reference))
        return decision["id"] if decision else None, None, False

    def finish(self, org_id, task_id, operation, attempt, lease, output, error, retry):
        with self.intake.transaction(org_id) as conn:
            task = conn.execute(
                "SELECT status FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s AND lease_id=%s FOR UPDATE",
                (org_id, task_id, lease),
            ).fetchone()
            if not task:
                return
            delay = 30 * attempt if retry and attempt < MAX_ATTEMPTS else None
            next_status = ("succeeded" if operation == "route" else "queued") if error is None else (
                "queued" if delay else "failed"
            )
            if task["status"] in ("paused", "cancelled"):
                next_status, delay = task["status"], None
            conn.execute(
                """UPDATE recruitment.agent_task_steps SET status=%s,error_code=%s,output_ref=%s,
                   finished_at=now(),next_retry_at=now()+make_interval(secs => %s)
                   WHERE org_id=%s AND task_id=%s AND step_key=%s AND attempt=%s""",
                ("failed" if error else "succeeded", error, output, delay, org_id, task_id, operation, attempt),
            )
            self.update(conn, org_id, task_id, next_status, error, delay)

    @staticmethod
    def update(conn, org_id, task_id, status, error, delay):
        conn.execute(
            """UPDATE recruitment.agent_tasks SET status=%s,generation=generation+1,error_code=%s,
               lease_id=NULL,leased_until=NULL,retry_after=now()+make_interval(secs => %s)
               WHERE org_id=%s AND id=%s""", (status, error, delay, org_id, task_id),
        )

    def sweep(self, org_id):
        with self.intake.transaction(org_id) as conn:
            rows = conn.execute(
                """SELECT id FROM recruitment.agent_tasks WHERE org_id=%s AND kind='screen' AND status IN ('queued','running')
                   AND (leased_until IS NULL OR leased_until<=now()) AND (retry_after IS NULL OR retry_after<=now())
                   ORDER BY id LIMIT 25""", (org_id,),
            ).fetchall()
        for row in rows:
            claim = self.claim(org_id, row["id"])
            if claim:
                task, operation, attempt, lease, run_reference = claim
                output, error, retry = self.execute(org_id, task, operation, run_reference)
                self.finish(org_id, task["id"], operation, attempt, lease, output, error, retry)
