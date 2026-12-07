BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE evaluation_reviews ADD COLUMN request_key text;
ALTER TABLE evaluation_reviews ADD COLUMN request_fingerprint text;
ALTER TABLE evaluation_reviews ADD UNIQUE(org_id,application_id,request_key);

ALTER TABLE recommendation_batches ADD COLUMN request_key text;
ALTER TABLE recommendation_batches ADD COLUMN request_fingerprint text;
ALTER TABLE recommendation_batches ADD COLUMN reviewer_id bigint;
ALTER TABLE recommendation_batches ADD UNIQUE(org_id,job_id,request_key);
ALTER TABLE recommendation_batches ADD FOREIGN KEY(org_id,reviewer_id) REFERENCES org_memberships;

ALTER TABLE application_decisions ADD COLUMN request_fingerprint text;
CREATE INDEX decisions_application_recent ON application_decisions(org_id,application_id,id DESC);

ALTER TABLE applications ADD COLUMN withdrawal_key text;
ALTER TABLE applications ADD COLUMN withdrawal_fingerprint text;

ALTER TABLE audit_logs ADD COLUMN job_id bigint;
ALTER TABLE audit_logs ADD FOREIGN KEY(org_id,job_id) REFERENCES jobs;
CREATE INDEX audit_job_recent ON audit_logs(org_id,job_id,id DESC);

COMMIT;
