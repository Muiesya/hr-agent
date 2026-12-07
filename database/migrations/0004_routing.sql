BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE routing_decisions ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE routing_decisions ADD COLUMN request_fingerprint text;
ALTER TABLE routing_decisions ADD COLUMN details jsonb NOT NULL DEFAULT '{}'
  CHECK (jsonb_typeof(details) = 'object');
ALTER TABLE routing_decisions ADD UNIQUE (org_id,id,application_id);

ALTER TABLE applications ADD COLUMN active_routing_id bigint;
ALTER TABLE applications ADD FOREIGN KEY (org_id,active_routing_id,id)
  REFERENCES routing_decisions(org_id,id,application_id);
CREATE INDEX routing_application_history ON routing_decisions(org_id,application_id,id DESC);

CREATE TABLE routing_evidence (
  org_id bigint,
  routing_id bigint,
  application_id bigint NOT NULL,
  evidence_id bigint,
  PRIMARY KEY (org_id,routing_id,evidence_id),
  FOREIGN KEY (org_id,routing_id,application_id) REFERENCES routing_decisions(org_id,id,application_id),
  FOREIGN KEY (org_id,application_id,evidence_id) REFERENCES evidence_items(org_id,application_id,id)
);
ALTER TABLE routing_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE routing_evidence FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON routing_evidence USING (org_id=request_org_id()) WITH CHECK (org_id=request_org_id());
CREATE TRIGGER stable_routing_evidence BEFORE UPDATE ON routing_evidence
  FOR EACH ROW EXECUTE FUNCTION reject_update();

COMMIT;
