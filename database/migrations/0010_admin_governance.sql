BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE job_hr_grants ADD COLUMN revoked_at timestamptz;

CREATE OR REPLACE FUNCTION intake_job_hr(subject text, wanted_org bigint, wanted_job bigint)
RETURNS TABLE (id bigint, status text, user_id bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT j.id,j.status,u.id FROM recruitment.jobs j
  JOIN recruitment.job_hr_grants g ON (g.org_id,g.job_id)=(j.org_id,j.id)
  JOIN recruitment.org_memberships m ON (m.org_id,m.user_id)=(g.org_id,g.user_id)
  JOIN recruitment.users u ON u.id=m.user_id
  WHERE wanted_org=recruitment.request_org_id() AND j.org_id=wanted_org AND j.id=wanted_job
    AND u.subject_id=subject AND m.active AND m.role='hr' AND g.revoked_at IS NULL
$$;

CREATE OR REPLACE FUNCTION erasure_job_actor(subject text, wanted_org bigint, wanted_job bigint)
RETURNS TABLE (user_id bigint, role text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT m.user_id,m.role FROM recruitment.org_memberships m
  JOIN recruitment.job_hr_grants g ON (g.org_id,g.user_id)=(m.org_id,m.user_id)
  JOIN recruitment.users u ON u.id=m.user_id
  WHERE m.org_id=wanted_org AND wanted_org=recruitment.request_org_id() AND g.job_id=wanted_job
    AND u.subject_id=subject AND m.active AND m.role IN ('hr','admin') AND g.revoked_at IS NULL
$$;

CREATE FUNCTION org_admin(subject text, wanted_org bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT m.user_id FROM recruitment.org_memberships m JOIN recruitment.users u ON u.id=m.user_id
  WHERE wanted_org=recruitment.request_org_id() AND m.org_id=wanted_org
    AND m.role='admin' AND m.active AND u.subject_id=subject
$$;
REVOKE ALL ON FUNCTION org_admin(text,bigint) FROM PUBLIC;

-- Provision one exact subject. Access to the global users relation stays inside this function.
CREATE FUNCTION admin_member_user(admin_subject text, wanted_org bigint, target_subject text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
DECLARE member_id bigint;
BEGIN
  IF recruitment.org_admin(admin_subject,wanted_org) IS NULL THEN
    RETURN NULL;
  END IF;
  INSERT INTO recruitment.users(subject_id) VALUES (target_subject) ON CONFLICT (subject_id) DO NOTHING;
  SELECT id INTO member_id FROM recruitment.users WHERE subject_id=target_subject;
  RETURN member_id;
END;
$$;
REVOKE ALL ON FUNCTION admin_member_user(text,bigint,text) FROM PUBLIC;

CREATE TABLE admin_command_receipts (
  org_id bigint,
  user_id bigint,
  request_key text,
  request_fingerprint text NOT NULL,
  result jsonb NOT NULL CHECK (jsonb_typeof(result)='object'),
  PRIMARY KEY (org_id,user_id,request_key),
  FOREIGN KEY (org_id,user_id) REFERENCES org_memberships
);
ALTER TABLE admin_command_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE admin_command_receipts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON admin_command_receipts USING (org_id=request_org_id()) WITH CHECK (org_id=request_org_id());

CREATE FUNCTION require_mail_credential_reference() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  IF length(NEW.credential_ref)>255 OR NEW.credential_ref !~
     '^vault://[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)*$' THEN
    RAISE EXCEPTION 'mail credential reference must be a vault path' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER mail_credential_reference BEFORE INSERT OR UPDATE OF credential_ref ON communication_accounts
FOR EACH ROW EXECUTE FUNCTION require_mail_credential_reference();

COMMIT;
