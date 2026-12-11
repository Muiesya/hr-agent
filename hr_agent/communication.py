"""Approval-bound mail, task recovery and signed reply archival."""

import hashlib
import hmac
import json
import re
import time
import uuid

from psycopg.errors import CheckViolation, UniqueViolation
from psycopg.types.json import Jsonb

from .hr_review import audit
from .ingest import IntakeError, fingerprint
from .mail_gateway import MailOutcome

MAX_ATTEMPTS = 3
STANDARD_QUESTIONS = {
    "interest": "请问您现在是否愿意进一步了解这个岗位？",
    "salary_expectation": "方便提供您对这个岗位的期望薪资范围吗？",
    "start_date": "如果继续推进，您预计最早什么时候可以到岗？",
}


class CommunicationService:
    def __init__(self, intake, provider, webhook_secret=None):
        if webhook_secret and len(webhook_secret) < 32:
            raise ValueError("mail webhook secret must be at least 32 bytes")
        self.intake = intake
        self.provider = provider
        self.webhook_secret = webhook_secret

    def application(self, conn, actor, application_id):
        row = conn.execute(
            "SELECT id,job_id,withdrawn_at FROM recruitment.applications WHERE org_id=%s AND id=%s",
            (actor.org_id, application_id),
        ).fetchone()
        if not row:
            raise IntakeError(404, "resource_not_found")
        grant = self.intake.authorize(conn, actor, job_id=row["job_id"])
        return row, grant["user_id"]

    def thread(self, conn, actor, thread_id, *, lock=False):
        row = conn.execute(
            """SELECT * FROM recruitment.communication_threads WHERE org_id=%s AND id=%s"""
            + (" FOR UPDATE" if lock else ""), (actor.org_id, thread_id),
        ).fetchone()
        if not row:
            raise IntakeError(404, "resource_not_found")
        application, user = self.application(conn, actor, row["application_id"])
        return row, application, user

    @staticmethod
    def existing_receipt(conn, scope, payload):
        row = conn.execute(
            """SELECT request_fingerprint,result FROM recruitment.hr_command_receipts
               WHERE (org_id,job_id,user_id,operation,request_key)=(%s,%s,%s,%s,%s)""", scope,
        ).fetchone()
        if row and row["request_fingerprint"] != fingerprint(payload):
            raise IntakeError(409, "idempotency_conflict")
        return row["result"] if row else None

    @staticmethod
    def save_receipt(conn, scope, payload, result):
        conn.execute(
            """INSERT INTO recruitment.hr_command_receipts
               (org_id,job_id,user_id,operation,request_key,request_fingerprint,result)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, fingerprint(payload), Jsonb(result)),
        )
        return result

    def open_thread(self, actor, application_id, key, account_id, topics=()):
        org_id = actor.org_id
        topics = sorted(set(topics))
        if any(topic not in STANDARD_QUESTIONS for topic in topics):
            raise IntakeError(400, "invalid_request")
        with self.intake.transaction(org_id) as conn:
            application, user = self.application(conn, actor, application_id)
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"thread:{org_id}:{application_id}",))
            receipt = (org_id, application["job_id"], user, f"open_thread:{application_id}", key)
            request = {"accountId": account_id, "standardTopics": topics}
            saved = self.existing_receipt(conn, receipt, request)
            if saved:
                return saved
            if application["withdrawn_at"]:
                raise IntakeError(409, "invalid_transition")
            account = conn.execute(
                "SELECT id FROM recruitment.communication_accounts WHERE org_id=%s AND id=%s AND active",
                (org_id, account_id),
            ).fetchone()
            if not account:
                raise IntakeError(404, "resource_not_found")
            row = conn.execute(
                """INSERT INTO recruitment.communication_threads (org_id,application_id,account_id,standard_topics)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (org_id,application_id,account_id) DO NOTHING RETURNING *""",
                (org_id, application_id, account_id, topics),
            ).fetchone()
            if not row:
                row = conn.execute(
                    """SELECT * FROM recruitment.communication_threads WHERE (org_id,application_id,account_id)=(%s,%s,%s)""",
                    (org_id, application_id, account_id),
                ).fetchone()
            return self.save_receipt(conn, receipt, request, self.thread_view(row))

    @staticmethod
    def thread_view(row):
        return {"id": str(row["id"]), "accountId": str(row["account_id"]),
                "mode": row["mode"], "version": row["revision"], "standardTopics": row["standard_topics"]}

    def threads(self, actor, application_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.application(conn, actor, application_id)
            rows = conn.execute(
                """SELECT * FROM recruitment.communication_threads WHERE org_id=%s AND application_id=%s
                   ORDER BY id DESC LIMIT 100""", (actor.org_id, application_id),
            ).fetchall()
            return {"items": [self.thread_view(item) for item in rows], "nextCursor": None}

    def drafts(self, actor, thread_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.thread(conn, actor, thread_id)
            rows = conn.execute(
                """SELECT o.*,a.decision AS approval_decision,t.id AS task_id FROM recruitment.outbound_actions o
                   LEFT JOIN recruitment.outbound_approvals a ON (a.org_id,a.action_id)=(o.org_id,o.id)
                   LEFT JOIN recruitment.agent_tasks t ON (t.org_id,t.outbound_action_id)=(o.org_id,o.id)
                   WHERE o.org_id=%s AND o.thread_id=%s ORDER BY o.id DESC LIMIT 100""", (actor.org_id, thread_id),
            ).fetchall()
            return {"items": [self.draft_view(row) for row in rows], "nextCursor": None}

    @staticmethod
    def draft_view(row):
        return {"id": str(row["id"]), "threadId": str(row["thread_id"]), "version": row["version"],
                "mode": row["mode"], "recipient": row["recipient"], "body": row["body"],
                "status": row["status"], "approvalId": str(row["approval_id"]) if row["approval_id"] else None,
                "approvalDecision": row.get("approval_decision"), "taskId": str(row["task_id"]) if row.get("task_id") else None}

    def draft(self, actor, thread_id, key, payload):
        org_id = actor.org_id
        digest = fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            thread, application, user = self.thread(conn, actor, thread_id, lock=True)
            scope_key = fingerprint({"userId": user, "key": key})
            previous_request = conn.execute(
                """SELECT * FROM recruitment.outbound_actions WHERE (org_id,thread_id,request_key)=(%s,%s,%s)""",
                (org_id, thread_id, scope_key),
            ).fetchone()
            if previous_request:
                if previous_request["request_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return self.draft_view(previous_request)
            if application["withdrawn_at"] or thread["mode"] != "agent":
                raise IntakeError(409, "invalid_transition")
            question = payload.get("verificationRequestId")
            if question and not conn.execute(
                "SELECT 1 FROM recruitment.verification_requests WHERE (org_id,application_id,id)=(%s,%s,%s)",
                (org_id, application["id"], question),
            ).fetchone():
                raise IntakeError(404, "resource_not_found")
            version, intention = 1, "hr:" + scope_key
            source = payload.get("previousActionId")
            if source:
                prior = conn.execute(
                    """SELECT * FROM recruitment.outbound_actions WHERE (org_id,thread_id,id)=(%s,%s,%s)""",
                    (org_id, thread_id, source),
                ).fetchone()
                if not prior or prior["status"] != "draft" or prior["mode"] != payload["mode"]:
                    raise IntakeError(409, "invalid_transition")
                question = question or prior["verification_request_id"]
                version, intention = prior["version"] + 1, prior["intention_key"]
                conn.execute(
                    "UPDATE recruitment.outbound_actions SET status='cancelled' WHERE org_id=%s AND id=%s",
                    (org_id, prior["id"]),
                )
            row = conn.execute(
                """INSERT INTO recruitment.outbound_actions(org_id,thread_id,intention_key,version,mode,recipient,
                   body,request_key,request_fingerprint,verification_request_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (org_id, thread_id, intention, version, payload["mode"], payload["recipient"], payload["body"],
                 scope_key, digest, question),
            ).fetchone()
            return self.draft_view(row)

    def approve(self, actor, action_id, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            action = conn.execute(
                "SELECT thread_id FROM recruitment.outbound_actions WHERE org_id=%s AND id=%s", (org_id, action_id),
            ).fetchone()
            if not action:
                raise IntakeError(404, "resource_not_found")
            thread, application, user = self.thread(conn, actor, action["thread_id"], lock=True)
            scope = (org_id, application["job_id"], user, f"outbound_approval:{action_id}", key)
            saved = self.existing_receipt(conn, scope, payload)
            if saved:
                return saved
            action = conn.execute(
                "SELECT * FROM recruitment.outbound_actions WHERE org_id=%s AND id=%s FOR UPDATE", (org_id, action_id),
            ).fetchone()
            if (action["version"] != payload["version"] or action["status"] != "draft"
                or thread["mode"] != "agent" or application["withdrawn_at"]):
                raise IntakeError(409, "invalid_transition")
            if conn.execute(
                "SELECT 1 FROM recruitment.outbound_approvals WHERE org_id=%s AND action_id=%s", (org_id, action_id),
            ).fetchone():
                raise IntakeError(409, "approval_already_recorded")
            approval = conn.execute(
                """INSERT INTO recruitment.outbound_approvals(org_id,action_id,approver_id,decision,request_fingerprint)
                   VALUES (%s,%s,%s,%s,%s) RETURNING id,decided_at""",
                (org_id, action_id, user, payload["decision"], fingerprint(payload)),
            ).fetchone()
            task_id = None
            if payload["decision"] == "approved":
                conn.execute(
                    "UPDATE recruitment.outbound_actions SET approval_id=%s WHERE org_id=%s AND id=%s",
                    (approval["id"], org_id, action_id),
                )
                task_id = self.queue_mail(conn, org_id, application["id"], action_id)
            result = {"id": str(approval["id"]), "actionId": str(action_id), "version": action["version"],
                      "decision": payload["decision"], "decidedAt": approval["decided_at"].isoformat(),
                      "taskId": str(task_id) if task_id else None}
            audit(conn, org_id, application["job_id"], user, application["id"], "outbound_approval",
                  payload.get("reason") or "Review of a fixed message version", None, result)
            return self.save_receipt(conn, scope, payload, result)

    @staticmethod
    def queue_mail(conn, org_id, application_id, action_id):
        row = conn.execute(
            """INSERT INTO recruitment.agent_tasks(org_id,application_id,task_key,kind,outbound_action_id,status,input_payload)
               VALUES (%s,%s,%s,'mail',%s,'queued',%s) RETURNING id""",
            (org_id, application_id, f"mail:{action_id}", action_id, Jsonb({"actionId": str(action_id)})),
        ).fetchone()
        return row["id"]

    def takeover(self, actor, thread_id, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            thread, application, user = self.thread(conn, actor, thread_id, lock=True)
            scope = (org_id, application["job_id"], user, f"takeover:{thread_id}", key)
            saved = self.existing_receipt(conn, scope, payload)
            if saved:
                return saved
            if thread["revision"] != payload["expectedVersion"]:
                raise IntakeError(409, "stale_version")
            if thread["mode"] != "agent":
                raise IntakeError(409, "invalid_transition")
            conn.execute(
                "UPDATE recruitment.communication_threads SET mode='human',revision=revision+1 WHERE org_id=%s AND id=%s",
                (org_id, thread_id),
            )
            conn.execute(
                """UPDATE recruitment.agent_tasks t SET status='paused',generation=generation+1
                   FROM recruitment.outbound_actions o WHERE (t.org_id,t.outbound_action_id)=(o.org_id,o.id)
                   AND t.org_id=%s AND o.thread_id=%s AND o.status='draft' AND t.status='queued'""", (org_id, thread_id),
            )
            dispatched = conn.execute(
                """SELECT id FROM recruitment.outbound_actions WHERE org_id=%s AND thread_id=%s
                   AND status IN ('dispatching','unknown','sent','failed') ORDER BY id""", (org_id, thread_id),
            ).fetchall()
            result = {"threadId": str(thread_id), "version": thread["revision"] + 1,
                      "alreadyDispatchedActionIds": [str(row["id"]) for row in dispatched]}
            audit(conn, org_id, application["job_id"], user, application["id"], "thread_takeover", payload["reason"],
                  {"mode": "agent"}, {"mode": "human", **result})
            return self.save_receipt(conn, scope, payload, result)

    def identify_mail_task(self, conn, org_id, task_id):
        return conn.execute(
            """SELECT t.outbound_action_id,a.thread_id FROM recruitment.agent_tasks t
               JOIN recruitment.outbound_actions a ON (t.org_id,t.outbound_action_id)=(a.org_id,a.id)
               WHERE t.org_id=%s AND t.id=%s AND t.kind='mail'""", (org_id, task_id),
        ).fetchone()

    def claim(self, org_id, task_id):
        with self.intake.transaction(org_id) as conn:
            identity = self.identify_mail_task(conn, org_id, task_id)
            if not identity:
                return None
            thread = conn.execute(
                "SELECT * FROM recruitment.communication_threads WHERE org_id=%s AND id=%s FOR UPDATE",
                (org_id, identity["thread_id"]),
            ).fetchone()
            task = conn.execute(
                """SELECT *,COALESCE(leased_until>now(),false) AS live,COALESCE(retry_after>now(),false) AS waiting
                   FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s FOR UPDATE""", (org_id, task_id),
            ).fetchone()
            if task["status"] not in ("queued", "running") or task["live"] or task["waiting"]:
                return None
            action = conn.execute(
                "SELECT * FROM recruitment.outbound_actions WHERE org_id=%s AND id=%s FOR UPDATE",
                (org_id, identity["outbound_action_id"]),
            ).fetchone()
            application = conn.execute(
                "SELECT withdrawn_at FROM recruitment.applications WHERE org_id=%s AND id=%s FOR UPDATE",
                (org_id, task["application_id"]),
            ).fetchone()
            account = conn.execute(
                "SELECT * FROM recruitment.communication_accounts WHERE org_id=%s AND id=%s",
                (org_id, thread["account_id"]),
            ).fetchone()
            if action["status"] in ("sent", "failed", "cancelled"):
                status = {"sent": "succeeded", "failed": "failed", "cancelled": "cancelled"}[action["status"]]
                self.update_task(conn, org_id, task_id, status, None)
                return None
            if action["status"] == "draft" and (thread["mode"] != "agent" or application["withdrawn_at"] or not account["active"]):
                self.update_task(conn, org_id, task_id, "paused", "dispatch_not_authorized")
                return None
            attempt = self.next_mail_attempt(conn, org_id, task_id)
            if attempt > MAX_ATTEMPTS:
                if action["status"] == "dispatching":
                    conn.execute(
                        "UPDATE recruitment.outbound_actions SET status='unknown' WHERE org_id=%s AND id=%s",
                        (org_id, action["id"]),
                    )
                self.update_task(conn, org_id, task_id, "failed", "provider_outcome_unknown")
                return None
            operation = "send" if action["status"] == "draft" else "reconcile"
            if operation == "send":
                if action["verification_request_id"] and not conn.execute(
                    """SELECT 1 FROM recruitment.verification_requests WHERE (org_id,application_id,id)=(%s,%s,%s)
                       AND status='pending'""", (org_id, task["application_id"], action["verification_request_id"]),
                ).fetchone():
                    self.update_task(conn, org_id, task_id, "cancelled", "question_already_resolved")
                    return None
                try:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE recruitment.outbound_actions SET status='dispatching' WHERE org_id=%s AND id=%s",
                            (org_id, action["id"]),
                        )
                except (CheckViolation, UniqueViolation):
                    self.update_task(conn, org_id, task_id, "paused", "dispatch_not_authorized")
                    return None
            lease = uuid.uuid4()
            conn.execute(
                """UPDATE recruitment.agent_tasks SET status='running',generation=generation+1,lease_id=%s,
                   leased_until=now()+interval '60 seconds',retry_after=NULL,error_code=NULL WHERE org_id=%s AND id=%s""",
                (lease, org_id, task_id),
            )
            idempotency = f"{org_id}:outbound:{action['id']}"
            conn.execute(
                """INSERT INTO recruitment.agent_task_steps(org_id,task_id,step_key,attempt,status,
                   idempotency_key,operation,started_at) VALUES (%s,%s,'mail',%s,'running',%s,%s,now())""",
                (org_id, task_id, attempt, idempotency, operation),
            )
            payload = {"accountKey": account["external_key"], "idempotencyKey": idempotency}
            if operation == "send":
                payload.update(recipient=action["recipient"], body=action["body"])
            return {"orgId": org_id, "taskId": task_id, "actionId": action["id"], "threadId": thread["id"],
                    "accountId": account["id"], "lease": lease, "attempt": attempt,
                    "operation": operation, "payload": payload}

    @staticmethod
    def next_mail_attempt(conn, org_id, task_id):
        conn.execute(
            """UPDATE recruitment.agent_task_steps SET status='failed',error_code='worker_interrupted',finished_at=now()
               WHERE org_id=%s AND task_id=%s AND step_key='mail' AND status='running'""", (org_id, task_id),
        )
        return conn.execute(
            """SELECT COALESCE(max(attempt),0)+1 AS attempt FROM recruitment.agent_task_steps
               WHERE org_id=%s AND task_id=%s AND step_key='mail'""", (org_id, task_id),
        ).fetchone()["attempt"]

    @staticmethod
    def update_task(conn, org_id, task_id, status, error, delay=None):
        conn.execute(
            """UPDATE recruitment.agent_tasks SET status=%s,generation=generation+1,error_code=%s,
               lease_id=NULL,leased_until=NULL,retry_after=now()+make_interval(secs => %s)
               WHERE org_id=%s AND id=%s""", (status, error, delay, org_id, task_id),
        )

    def finish(self, claim, outcome):
        status = outcome.status
        if status == "sent" and not outcome.receipt:
            status = "unknown"
        org_id, task_id = claim["orgId"], claim["taskId"]
        with self.intake.transaction(org_id) as conn:
            conn.execute(
                "SELECT id FROM recruitment.communication_threads WHERE org_id=%s AND id=%s FOR UPDATE",
                (org_id, claim["threadId"]),
            )
            task = conn.execute(
                """SELECT status FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s AND lease_id=%s FOR UPDATE""",
                (org_id, task_id, claim["lease"]),
            ).fetchone()
            if not task:
                return
            conn.execute(
                """UPDATE recruitment.outbound_actions SET status=%s,provider_receipt=COALESCE(%s,provider_receipt)
                   WHERE org_id=%s AND id=%s AND (status='dispatching' OR (status='unknown' AND %s<>'unknown'))""",
                (status, outcome.receipt if status == "sent" else None, org_id, claim["actionId"], status),
            )
            if status == "sent":
                application = conn.execute(
                    """SELECT a.erasure_started_at FROM recruitment.applications a JOIN recruitment.communication_threads t
                       ON (t.org_id,t.application_id)=(a.org_id,a.id) WHERE (t.org_id,t.id)=(%s,%s) FOR UPDATE OF a""",
                    (org_id, claim["threadId"]),
                ).fetchone()
                if not application["erasure_started_at"]:
                    action = conn.execute(
                        "SELECT body FROM recruitment.outbound_actions WHERE org_id=%s AND id=%s", (org_id, claim["actionId"]),
                    ).fetchone()
                    self.archive(conn, org_id, claim["accountId"], claim["threadId"], outcome.receipt, "outbound",
                                 action["body"], action_id=claim["actionId"])
            error = {"sent": None, "failed": "provider_rejected", "unknown": "provider_outcome_unknown"}[status]
            delay = 30 * claim["attempt"] if status == "unknown" and claim["attempt"] < MAX_ATTEMPTS else None
            conn.execute(
                """UPDATE recruitment.agent_task_steps SET status=%s,error_code=%s,output_ref=%s,
                   finished_at=now(),next_retry_at=now()+make_interval(secs => %s)
                   WHERE org_id=%s AND task_id=%s AND step_key='mail' AND attempt=%s""",
                ("succeeded" if status == "sent" else "failed", error, outcome.receipt, delay, org_id, task_id, claim["attempt"]),
            )
            next_status = "succeeded" if status == "sent" else ("queued" if delay else "failed")
            if task["status"] in ("paused", "cancelled"):
                next_status, delay = task["status"], None
            self.update_task(conn, org_id, task_id, next_status, error, delay)

    def tick(self, org_id):
        with self.intake.transaction(org_id) as conn:
            ready = conn.execute(
                """SELECT id FROM recruitment.agent_tasks WHERE org_id=%s AND kind='mail' AND status IN ('queued','running')
                   AND (leased_until IS NULL OR leased_until<=now()) AND (retry_after IS NULL OR retry_after<=now())
                   ORDER BY id LIMIT 25""", (org_id,),
            ).fetchall()
        for row in ready:
            claim = self.claim(org_id, row["id"])
            if claim:
                try:
                    outcome = self.provider.send(claim["payload"]) if claim["operation"] == "send" else (
                        self.provider.reconcile(claim["payload"])
                    )
                except (TimeoutError, OSError):
                    outcome = MailOutcome("unknown")
                self.finish(claim, outcome)

    def prepare_followups(self, org_id):
        with self.intake.transaction(org_id) as conn:
            eligible = conn.execute(
                """SELECT t.id FROM recruitment.communication_threads t JOIN recruitment.applications a
                     ON (t.org_id,t.application_id)=(a.org_id,a.id)
                   WHERE t.org_id=%s AND t.mode='agent' AND a.withdrawn_at IS NULL
                     AND cardinality(t.standard_topics)>0 ORDER BY t.id LIMIT 25""", (org_id,),
            ).fetchall()
        for thread in eligible:
            self.prepare_standard_question(org_id, thread["id"])

    def prepare_first_drafts(self, org_id):
        with self.intake.transaction(org_id) as conn:
            eligible = conn.execute(
                """SELECT t.id AS thread_id,q.id AS question_id,q.question,p.email
                   FROM recruitment.communication_threads t
                   JOIN recruitment.applications a ON (t.org_id,t.application_id)=(a.org_id,a.id)
                   JOIN recruitment.routing_decisions r ON (a.org_id,a.active_routing_id)=(r.org_id,r.id)
                   JOIN LATERAL (
                     SELECT id,question FROM recruitment.verification_requests
                     WHERE org_id=a.org_id AND application_id=a.id AND question_key LIKE 'route:%%'
                       AND status='pending' ORDER BY id LIMIT 1
                   ) q ON true
                   JOIN LATERAL (
                     SELECT min(b.contact->>'email') AS email FROM recruitment.intake_files f
                     JOIN recruitment.intake_batches b ON (f.org_id,f.batch_id)=(b.org_id,b.id)
                     WHERE f.org_id=a.org_id AND f.application_id=a.id AND b.channel='form'
                     HAVING count(DISTINCT b.contact->>'email')=1
                   ) p ON true
                   WHERE t.org_id=%s AND t.mode='agent' AND r.route='needs_info' AND a.withdrawn_at IS NULL
                     AND NOT EXISTS (SELECT 1 FROM recruitment.outbound_actions o
                        WHERE (o.org_id,o.thread_id)=(t.org_id,t.id) AND o.mode='first_contact'
                          AND o.status<>'cancelled')
                   ORDER BY t.id LIMIT 25 FOR UPDATE OF t SKIP LOCKED""", (org_id,),
            ).fetchall()
            for row in eligible:
                conn.execute(
                    """INSERT INTO recruitment.outbound_actions(org_id,thread_id,intention_key,mode,recipient,body,verification_request_id)
                       VALUES (%s,%s,%s,'first_contact',%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (org_id, row["thread_id"], f"first-question:{row['question_id']}", row["email"],
                     "您好，感谢您投递该岗位。为便于继续审核，" + row["question"], row["question_id"]),
                )

    def prepare_standard_question(self, org_id, thread_id):
        with self.intake.transaction(org_id) as conn:
            thread = conn.execute(
                """SELECT * FROM recruitment.communication_threads WHERE org_id=%s AND id=%s AND mode='agent' FOR UPDATE""",
                (org_id, thread_id),
            ).fetchone()
            if not thread:
                return
            first = conn.execute(
                """SELECT o.recipient FROM recruitment.outbound_actions o
                   WHERE o.org_id=%s AND o.thread_id=%s AND o.mode='first_contact' AND o.status='sent'
                     AND EXISTS (SELECT 1 FROM recruitment.communication_messages m
                       WHERE (m.org_id,m.reply_to_action_id)=(o.org_id,o.id) AND m.direction='inbound')
                     AND NOT EXISTS (SELECT 1 FROM recruitment.outbound_actions another
                       WHERE (another.org_id,another.thread_id)=(o.org_id,o.thread_id)
                         AND another.status IN ('draft','dispatching','unknown'))""", (org_id, thread_id),
            ).fetchone()
            if not first:
                return
            # Send only one approved topic at a time and wait for its answer before continuing.
            if conn.execute(
                """SELECT 1 FROM recruitment.verification_requests WHERE org_id=%s AND application_id=%s
                   AND question_key LIKE 'standard:%%' AND status='pending' LIMIT 1""",
                (org_id, thread["application_id"]),
            ).fetchone():
                return
            for topic, question in STANDARD_QUESTIONS.items():
                if topic not in thread["standard_topics"]:
                    continue
                key = f"standard:{topic}"
                request = conn.execute(
                    """INSERT INTO recruitment.verification_requests(org_id,application_id,question_key,question)
                       VALUES (%s,%s,%s,%s) ON CONFLICT (org_id,application_id,question_key) DO NOTHING RETURNING id""",
                    (org_id, thread["application_id"], key, question),
                ).fetchone()
                if request:
                    action = conn.execute(
                        """INSERT INTO recruitment.outbound_actions(org_id,thread_id,intention_key,mode,recipient,body,verification_request_id)
                           VALUES (%s,%s,%s,'standard_follow_up',%s,%s,%s) RETURNING id""",
                        (org_id, thread_id, key, first["recipient"], question, request["id"]),
                    ).fetchone()
                    self.queue_mail(conn, org_id, thread["application_id"], action["id"])
                    return

    def task_for_hr(self, conn, actor, task_id, *, lock=False):
        identity = self.identify_mail_task(conn, actor.org_id, task_id)
        if identity and lock:
            conn.execute(
                "SELECT id FROM recruitment.communication_threads WHERE org_id=%s AND id=%s FOR UPDATE",
                (actor.org_id, identity["thread_id"]),
            )
        task = conn.execute(
            "SELECT * FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
            (actor.org_id, task_id),
        ).fetchone()
        if not task:
            raise IntakeError(404, "resource_not_found")
        application, reviewer = self.application(conn, actor, task["application_id"])
        return task, application, reviewer, identity

    def transition(self, actor, task_id, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            task, application, user, identity = self.task_for_hr(conn, actor, task_id, lock=True)
            scope = (org_id, application["job_id"], user, f"task_transition:{task_id}", key)
            saved = self.existing_receipt(conn, scope, payload)
            if saved:
                return saved
            if task["generation"] != payload["expectedVersion"]:
                raise IntakeError(409, "stale_version")
            command = payload["command"]
            moves = {"queued": {"pause": "paused", "cancel": "cancelled"},
                     "running": {"pause": "paused", "cancel": "cancelled"},
                     "paused": {"resume": "queued", "cancel": "cancelled"}}
            destination = moves.get(task["status"], {}).get(command)
            if destination is None:
                raise IntakeError(409, "invalid_transition")
            if command == "resume":
                if application["withdrawn_at"]:
                    raise IntakeError(409, "invalid_transition")
                if identity:
                    current = conn.execute(
                        """SELECT t.mode,o.status FROM recruitment.communication_threads t
                           JOIN recruitment.outbound_actions o ON (t.org_id,t.id)=(o.org_id,o.thread_id)
                           WHERE t.org_id=%s AND o.id=%s""", (org_id, identity["outbound_action_id"]),
                    ).fetchone()
                    if current["mode"] != "agent" and current["status"] == "draft":
                        raise IntakeError(409, "dispatch_not_authorized")
            conn.execute(
                """UPDATE recruitment.agent_tasks SET status=%s,generation=generation+1,retry_after=NULL
                   WHERE org_id=%s AND id=%s""", (destination, org_id, task_id),
            )
            result = {"id": str(task_id), "status": destination, "version": task["generation"] + 1}
            audit(conn, org_id, application["job_id"], user, application["id"], "agent_task_transition",
                  payload["reason"], {"status": task["status"]}, result)
            return self.save_receipt(conn, scope, payload, result)

    def task(self, actor, task_id):
        with self.intake.transaction(actor.org_id) as conn:
            row, application, _, _ = self.task_for_hr(conn, actor, task_id)
            steps = conn.execute(
                """SELECT step_key,attempt,operation,status,error_code,output_ref,started_at,finished_at
                   FROM recruitment.agent_task_steps WHERE org_id=%s AND task_id=%s ORDER BY started_at,step_key,attempt""",
                (actor.org_id, task_id),
            ).fetchall()
            transition = conn.execute(
                """SELECT max(occurred_at) AS occurred_at FROM recruitment.audit_logs
                   WHERE org_id=%s AND job_id=%s AND object_type='application' AND object_ref=%s
                     AND action='agent_task_transition' AND after_values->>'id'=%s""",
                (actor.org_id, application["job_id"], str(application["id"]), str(task_id)),
            ).fetchone()["occurred_at"]
            timestamps = [row["created_at"], transition]
            timestamps.extend(step["finished_at"] or step["started_at"] for step in steps)
            return {"id": str(task_id), "status": row["status"], "version": row["generation"],
                    "lastTransitionAt": max(value for value in timestamps if value is not None).isoformat(),
                    "kind": row["kind"], "errorCode": row["error_code"], "steps": [
                        {"key": step["step_key"], "attempt": step["attempt"], "operation": step["operation"],
                         "status": step["status"], "errorCode": step["error_code"], "outputRef": step["output_ref"],
                         "durationMs": round((step["finished_at"] - step["started_at"]).total_seconds() * 1000)
                         if step["started_at"] and step["finished_at"] else None} for step in steps
                    ]}

    def validate_webhook(self, timestamp, signature, payload):
        if (not self.webhook_secret or not re.fullmatch(r"[0-9]{9,12}", timestamp or "")
            or not re.fullmatch(r"[0-9a-f]{64}", signature or "")):
            raise IntakeError(401, "invalid_signature")
        expected = hmac.new(self.webhook_secret, timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
        if abs(time.time() - int(timestamp)) > 300 or not hmac.compare_digest(expected, signature):
            raise IntakeError(401, "invalid_signature")

    def archive(self, conn, org_id, account_id, thread_id, message_key, direction, body,
                *, action_id=None, reply_to=None, digest=None):
        uploaded = str(uuid.uuid4()) + ".mail.json"
        self.intake.write_object(self.intake.root / uploaded, json.dumps({"body": body}, ensure_ascii=False).encode())
        conn.execute(
            """INSERT INTO recruitment.communication_messages(org_id,account_id,thread_id,action_id,external_message_key,
               direction,body_object_key,reply_to_action_id,payload_fingerprint) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (org_id, account_id, thread_id, action_id, message_key, direction, uploaded, reply_to, digest),
        )

    def receive(self, provider, payload):
        org_id = int(payload["orgId"])
        with self.intake.transaction(org_id) as conn:
            account = conn.execute(
                """SELECT id FROM recruitment.communication_accounts WHERE org_id=%s AND provider=%s AND external_key=%s
                   AND active""", (org_id, provider, payload["accountKey"]),
            ).fetchone()
            if not account:
                raise IntakeError(404, "resource_not_found")
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                         (f"webhook:{org_id}:{account['id']}:{payload['messageId']}",))
            digest = fingerprint(payload)
            existing = conn.execute(
                """SELECT payload_fingerprint FROM recruitment.communication_messages WHERE
                   (org_id,account_id,external_message_key)=(%s,%s,%s)""", (org_id, account["id"], payload["messageId"]),
            ).fetchone()
            if existing:
                if existing["payload_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return
            matches = conn.execute(
                """SELECT o.id,o.thread_id,o.verification_request_id,t.application_id
                   FROM recruitment.outbound_actions o JOIN recruitment.communication_threads t
                   ON (o.org_id,o.thread_id)=(t.org_id,t.id)
                   WHERE (o.org_id,t.account_id,o.provider_receipt)=(%s,%s,%s) AND o.status='sent' LIMIT 2""",
                (org_id, account["id"], payload["inReplyTo"]),
            ).fetchall()
            if len(matches) != 1:
                raise IntakeError(409, "reply_needs_matching")
            action = matches[0]
            conn.execute("SELECT id FROM recruitment.communication_threads WHERE (org_id,id)=(%s,%s) FOR UPDATE",
                         (org_id, action["thread_id"]))
            application = conn.execute(
                "SELECT erasure_started_at FROM recruitment.applications WHERE (org_id,id)=(%s,%s) FOR UPDATE",
                (org_id, action["application_id"]),
            ).fetchone()
            if application["erasure_started_at"]:
                return
            self.archive(conn, org_id, account["id"], action["thread_id"], payload["messageId"],
                         "inbound", payload["body"], reply_to=action["id"], digest=digest)
            if action["verification_request_id"]:
                question = conn.execute(
                    """SELECT id FROM recruitment.verification_requests WHERE (org_id,application_id,id)=(%s,%s,%s)
                       AND status IN ('pending','answered') FOR UPDATE""",
                    (org_id, action["application_id"], action["verification_request_id"]),
                ).fetchone()
                if question:
                    conn.execute(
                        """INSERT INTO recruitment.verification_responses(org_id,request_id,application_id,round,response)
                           SELECT %s,%s,%s,COALESCE(max(round),0)+1,%s FROM recruitment.verification_responses
                           WHERE org_id=%s AND request_id=%s""",
                        (org_id, question["id"], action["application_id"], payload["body"], org_id, question["id"]),
                    )
                    conn.execute(
                        "UPDATE recruitment.verification_requests SET status='answered' WHERE org_id=%s AND id=%s",
                        (org_id, question["id"]),
                    )

    def messages(self, actor, thread_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.thread(conn, actor, thread_id)
            rows = conn.execute(
                """SELECT id,direction,body_object_key,archived_at FROM recruitment.communication_messages
                   WHERE org_id=%s AND thread_id=%s ORDER BY id DESC LIMIT 100""", (actor.org_id, thread_id),
            ).fetchall()
            items = []
            for row in rows:
                path = row["body_object_key"]
                preview = None
                if re.fullmatch(r"[0-9a-f-]{36}\.mail\.json", path):
                    try:
                        preview = json.loads((self.intake.root / path).read_bytes())["body"][:4000]
                    except (OSError, ValueError):
                        pass
                items.append({"id": str(row["id"]), "direction": row["direction"], "bodyPreview": preview,
                              "recordedAt": row["archived_at"].isoformat()})
            return {"items": items, "nextCursor": None}
