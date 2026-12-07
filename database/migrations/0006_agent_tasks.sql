BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE communication_threads ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision > 0);
ALTER TABLE communication_threads ADD COLUMN standard_topics text[] NOT NULL DEFAULT '{}'
  CHECK (standard_topics <@ ARRAY['interest','salary_expectation','start_date']);
CREATE UNIQUE INDEX one_mail_thread_per_account ON communication_threads(org_id,application_id,account_id);
ALTER TABLE outbound_actions ADD COLUMN request_key text;
ALTER TABLE outbound_actions ADD COLUMN request_fingerprint text;
ALTER TABLE outbound_actions ADD COLUMN verification_request_id bigint;
ALTER TABLE outbound_actions ADD FOREIGN KEY(org_id,verification_request_id) REFERENCES verification_requests;
ALTER TABLE outbound_actions ADD UNIQUE(org_id,thread_id,request_key);
ALTER TABLE outbound_approvals ADD COLUMN request_fingerprint text;
ALTER TABLE communication_messages ADD COLUMN reply_to_action_id bigint;
ALTER TABLE communication_messages ADD COLUMN payload_fingerprint text;
ALTER TABLE communication_messages ADD FOREIGN KEY(org_id,reply_to_action_id,thread_id)
  REFERENCES outbound_actions(org_id,id,thread_id);
CREATE INDEX outbound_receipt_lookup ON outbound_actions(org_id,provider_receipt) WHERE provider_receipt IS NOT NULL;

ALTER TABLE agent_tasks ADD COLUMN kind text NOT NULL DEFAULT 'generic'
  CHECK (kind IN ('generic','screen','mail'));
ALTER TABLE agent_tasks ADD COLUMN outbound_action_id bigint;
ALTER TABLE agent_tasks ADD COLUMN input_payload jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(input_payload) = 'object');
ALTER TABLE agent_tasks ADD COLUMN lease_id uuid;
ALTER TABLE agent_tasks ADD COLUMN leased_until timestamptz;
ALTER TABLE agent_tasks ADD COLUMN retry_after timestamptz;
ALTER TABLE agent_tasks ADD COLUMN error_code text;
ALTER TABLE agent_tasks ADD CHECK ((lease_id IS NULL)=(leased_until IS NULL));
ALTER TABLE agent_tasks ADD CHECK ((kind='mail')=(outbound_action_id IS NOT NULL));
ALTER TABLE agent_tasks ADD FOREIGN KEY(org_id,outbound_action_id) REFERENCES outbound_actions;
ALTER TABLE agent_tasks ADD UNIQUE(org_id,outbound_action_id);
CREATE INDEX agent_ready_tasks ON agent_tasks(org_id,kind,id) WHERE status IN ('queued','running');
ALTER TABLE agent_task_steps ADD COLUMN operation text;

CREATE TABLE hr_command_receipts (
  org_id bigint,
  job_id bigint,
  user_id bigint,
  operation text,
  request_key text,
  request_fingerprint text NOT NULL,
  result jsonb NOT NULL,
  PRIMARY KEY(org_id,job_id,user_id,operation,request_key),
  FOREIGN KEY(org_id,job_id) REFERENCES jobs,
  FOREIGN KEY(org_id,user_id) REFERENCES org_memberships
);
ALTER TABLE hr_command_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE hr_command_receipts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON hr_command_receipts USING (org_id=request_org_id()) WITH CHECK (org_id=request_org_id());

COMMIT;
