BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE data_erasure_requests DROP CONSTRAINT data_erasure_requests_check1;
ALTER TABLE data_erasure_requests ADD CONSTRAINT erasure_request_metadata CHECK (
  num_nonnulls(job_id,requested_by,reason,request_key,request_fingerprint)=0 OR
  (num_nonnulls(requested_by,reason,request_key,request_fingerprint)=4
   AND length(reason)<=2000 AND reason ~ '[^[:space:]]')
);

CREATE FUNCTION retention_candidate_since(wanted_org bigint, wanted_candidate bigint) RETURNS timestamptz
LANGUAGE sql STABLE SET search_path = pg_catalog, recruitment AS $$
  WITH RECURSIVE family AS (
    SELECT c.id,c.created_at,c.erasure_started_at FROM recruitment.candidates c
    WHERE (c.org_id,c.id)=(wanted_org,wanted_candidate) AND c.canonical_candidate_id IS NULL
      AND wanted_org=recruitment.request_org_id()
    UNION ALL
    SELECT c.id,c.created_at,c.erasure_started_at FROM recruitment.candidates c
    JOIN family f ON c.canonical_candidate_id=f.id WHERE c.org_id=wanted_org
  )
  SELECT greatest((SELECT max(created_at) FROM family),
                  (SELECT max(s.collected_at) FROM recruitment.candidate_sources s JOIN family f ON s.candidate_id=f.id
                   WHERE s.org_id=wanted_org))
  WHERE NOT EXISTS (SELECT FROM family WHERE erasure_started_at IS NOT NULL)
    AND NOT EXISTS (SELECT FROM recruitment.applications a JOIN family f ON a.candidate_id=f.id
                    WHERE a.org_id=wanted_org)
$$;
REVOKE ALL ON FUNCTION retention_candidate_since(bigint,bigint) FROM PUBLIC;

CREATE FUNCTION admin_retention_candidates(subject text, wanted_org bigint, days integer, after_id bigint, page_size integer)
RETURNS TABLE (id bigint, eligible_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT c.id,r.retained_since+make_interval(secs=>days*86400.0)
  FROM recruitment.candidates c
  CROSS JOIN LATERAL (SELECT recruitment.retention_candidate_since(wanted_org,c.id) AS retained_since) r
  WHERE recruitment.org_admin(subject,wanted_org) IS NOT NULL AND c.org_id=wanted_org AND c.id>after_id
    AND c.canonical_candidate_id IS NULL AND c.erasure_started_at IS NULL AND days BETWEEN 1 AND 36500
    AND r.retained_since <= now()-make_interval(secs=>days*86400.0)
    AND NOT EXISTS (SELECT FROM recruitment.data_erasure_requests e
                    WHERE (e.org_id,e.candidate_id)=(c.org_id,c.id) AND e.status IN ('pending','running','completed'))
  ORDER BY c.id LIMIT least(greatest(page_size,1),101)
$$;
REVOKE ALL ON FUNCTION admin_retention_candidates(text,bigint,integer,bigint,integer) FROM PUBLIC;

CREATE FUNCTION admin_retention_request(subject text, wanted_org bigint, wanted_candidate bigint,
                                       days integer, submitted_key text, digest text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
DECLARE admin_id bigint; request_id bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(wanted_org);
  admin_id := recruitment.org_admin(subject,wanted_org);
  IF admin_id IS NULL OR days NOT BETWEEN 1 AND 36500 THEN RETURN NULL; END IF;
  IF NOT (coalesce(recruitment.retention_candidate_since(wanted_org,wanted_candidate)
         <= now()-make_interval(secs=>days*86400.0),false)) OR EXISTS (
    SELECT FROM recruitment.data_erasure_requests
    WHERE (org_id,candidate_id)=(wanted_org,wanted_candidate) AND status IN ('pending','running','completed')
  ) THEN RETURN NULL; END IF;
  INSERT INTO recruitment.data_erasure_requests
    (org_id,candidate_id,requested_by,reason,request_key,request_fingerprint)
  VALUES (wanted_org,wanted_candidate,admin_id,'Retention cleanup approved by administrator',submitted_key,digest)
  RETURNING id INTO request_id;
  RETURN request_id;
END;
$$;
REVOKE ALL ON FUNCTION admin_retention_request(text,bigint,bigint,integer,text,text) FROM PUBLIC;
CREATE POLICY erasure_job_required_for_runtime ON data_erasure_requests AS RESTRICTIVE FOR INSERT
WITH CHECK (job_id IS NOT NULL OR current_user=pg_get_userbyid((
  SELECT proowner FROM pg_proc WHERE oid='recruitment.admin_retention_request(text,bigint,bigint,integer,text,text)'::regprocedure
)));

-- The operator supplies names from its private object directory. No tenant or content is returned.
CREATE FUNCTION unlinked_model_artifacts(wanted_keys text[]) RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT k.key FROM unnest(wanted_keys) k(key)
  WHERE NOT EXISTS (SELECT FROM recruitment.evaluation_runs e WHERE
    e.output_object_key=k.key OR substring(k.key,1,36)::uuid=ANY(e.artifact_leases)
    OR substring(k.key,1,36)::uuid=e.worker_lease)
$$;
REVOKE ALL ON FUNCTION unlinked_model_artifacts(text[]) FROM PUBLIC;

COMMIT;
