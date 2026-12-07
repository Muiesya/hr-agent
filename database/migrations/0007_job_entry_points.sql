BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE jobs ADD COLUMN creator_id bigint;
ALTER TABLE jobs ADD COLUMN request_key text;
ALTER TABLE jobs ADD COLUMN request_fingerprint text;
ALTER TABLE jobs ADD FOREIGN KEY(org_id,creator_id) REFERENCES org_memberships;
ALTER TABLE jobs ADD UNIQUE(org_id,creator_id,request_key);

ALTER TABLE job_versions ADD COLUMN author_id bigint;
ALTER TABLE job_versions ADD COLUMN request_key text;
ALTER TABLE job_versions ADD COLUMN request_fingerprint text;
ALTER TABLE job_versions ADD FOREIGN KEY(org_id,author_id) REFERENCES org_memberships;
ALTER TABLE job_versions ADD UNIQUE(org_id,job_id,author_id,request_key);

CREATE FUNCTION job_creator(subject text, wanted_org bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT m.user_id FROM recruitment.org_memberships m JOIN recruitment.users u ON u.id=m.user_id
  WHERE wanted_org=recruitment.request_org_id() AND m.org_id=wanted_org
    AND m.active AND m.role='hr' AND u.subject_id=subject
$$;
REVOKE ALL ON FUNCTION job_creator(text,bigint) FROM PUBLIC;

COMMIT;
