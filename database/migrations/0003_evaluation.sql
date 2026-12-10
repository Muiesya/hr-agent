BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE job_requirements ADD COLUMN rule_config jsonb
  CHECK (rule_config IS NULL OR jsonb_typeof(rule_config) = 'object');

ALTER TABLE applications ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision > 0);

ALTER TABLE evaluation_runs ADD COLUMN worker_lease uuid;
ALTER TABLE evaluation_runs ADD COLUMN leased_until timestamptz;
ALTER TABLE evaluation_runs ADD COLUMN attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3);
ALTER TABLE evaluation_runs ADD COLUMN finished_at timestamptz;
ALTER TABLE evaluation_runs ADD COLUMN error_code text;
ALTER TABLE evaluation_runs ADD COLUMN retry_after timestamptz;
ALTER TABLE evaluation_runs ADD CHECK ((worker_lease IS NULL) = (leased_until IS NULL));
ALTER TABLE evaluation_runs ADD CHECK (status = 'pending' OR worker_lease IS NULL);
CREATE INDEX pending_evaluation_runs ON evaluation_runs(org_id, id) WHERE status='pending';

ALTER TABLE evaluation_dimension_scores ADD COLUMN strengths text;

CREATE TABLE evaluation_dimension_evidence (
  org_id bigint,
  score_id bigint,
  run_id bigint NOT NULL,
  application_id bigint NOT NULL,
  evidence_id bigint,
  PRIMARY KEY (org_id,score_id,evidence_id),
  FOREIGN KEY (org_id,score_id,run_id,application_id)
    REFERENCES evaluation_dimension_scores(org_id,id,run_id,application_id),
  FOREIGN KEY (org_id,application_id,evidence_id) REFERENCES evidence_items(org_id,application_id,id)
);
ALTER TABLE evaluation_dimension_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluation_dimension_evidence FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON evaluation_dimension_evidence
  USING (org_id=request_org_id()) WITH CHECK (org_id=request_org_id());
CREATE TRIGGER freeze_dimension_evidence
  BEFORE INSERT OR UPDATE ON evaluation_dimension_evidence
  FOR EACH ROW EXECUTE FUNCTION freeze_evaluation_item();

COMMIT;
