BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

CREATE FUNCTION retention_candidate_eligibility(wanted_org bigint, wanted_candidate bigint)
RETURNS TABLE (retained_since timestamptz, source text)
LANGUAGE sql STABLE SET search_path = pg_catalog, recruitment AS $$
  WITH RECURSIVE family AS (
    SELECT c.id,c.created_at,c.erasure_started_at FROM recruitment.candidates c
    WHERE (c.org_id,c.id)=(wanted_org,wanted_candidate) AND c.canonical_candidate_id IS NULL
      AND wanted_org=recruitment.request_org_id()
    UNION ALL
    SELECT c.id,c.created_at,c.erasure_started_at FROM recruitment.candidates c
    JOIN family f ON c.canonical_candidate_id=f.id WHERE c.org_id=wanted_org
  ), applications AS (
    SELECT a.id, greatest(a.withdrawn_at, CASE WHEN d.decision='close' THEN d.decided_at END) AS terminal_at
    FROM recruitment.applications a JOIN family f ON a.candidate_id=f.id
    LEFT JOIN LATERAL (
      SELECT decision,decided_at FROM recruitment.application_decisions
      WHERE (org_id,application_id)=(a.org_id,a.id) ORDER BY id DESC LIMIT 1
    ) d ON true
    WHERE a.org_id=wanted_org
  )
  SELECT CASE WHEN EXISTS (SELECT FROM applications) THEN (SELECT max(terminal_at) FROM applications)
              ELSE greatest((SELECT max(created_at) FROM family),
                   (SELECT max(s.collected_at) FROM recruitment.candidate_sources s
                    JOIN family f ON s.candidate_id=f.id WHERE s.org_id=wanted_org)) END,
         CASE WHEN EXISTS (SELECT FROM applications) THEN 'terminal_application' ELSE 'no_application' END
  WHERE NOT EXISTS (SELECT FROM family WHERE erasure_started_at IS NOT NULL)
    AND NOT EXISTS (SELECT FROM applications WHERE terminal_at IS NULL)
    AND NOT EXISTS (
      SELECT FROM recruitment.evaluation_runs e JOIN applications a ON a.id=e.application_id
      WHERE e.org_id=wanted_org AND e.status IN ('pending','running')
    )
    AND NOT EXISTS (
      SELECT FROM recruitment.agent_tasks t JOIN applications a ON a.id=t.application_id
      WHERE t.org_id=wanted_org AND t.status IN ('queued','running','paused')
    )
    AND NOT EXISTS (
      SELECT FROM recruitment.communication_threads t JOIN applications a ON a.id=t.application_id
      JOIN recruitment.outbound_actions o ON (o.org_id,o.thread_id)=(t.org_id,t.id)
      WHERE t.org_id=wanted_org AND o.status IN ('dispatching','unknown')
    )
$$;
REVOKE ALL ON FUNCTION retention_candidate_eligibility(bigint,bigint) FROM PUBLIC;

-- Preserve the signature and ACL used by the existing approval function.
CREATE OR REPLACE FUNCTION retention_candidate_since(wanted_org bigint, wanted_candidate bigint)
RETURNS timestamptz LANGUAGE sql STABLE SET search_path = pg_catalog, recruitment AS $$
  SELECT retained_since FROM recruitment.retention_candidate_eligibility(wanted_org,wanted_candidate)
$$;

CREATE FUNCTION admin_retention_candidates_with_source(subject text, wanted_org bigint, days integer,
                                                       after_id bigint, page_size integer)
RETURNS TABLE (id bigint, eligible_at timestamptz, source text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT c.id,c.eligible_at,r.source
  FROM recruitment.admin_retention_candidates(subject,wanted_org,days,after_id,page_size) c
  CROSS JOIN LATERAL recruitment.retention_candidate_eligibility(wanted_org,c.id) r
  ORDER BY c.id
$$;
REVOKE ALL ON FUNCTION admin_retention_candidates_with_source(text,bigint,integer,bigint,integer) FROM PUBLIC;

-- Keep the existing admin and erasure roles working on upgraded databases.
DO $$
DECLARE grant_target record;
BEGIN
  FOR grant_target IN
    SELECT r.rolname, CASE WHEN p.proname='retention_candidate_since'
      THEN 'recruitment.retention_candidate_eligibility(bigint,bigint)'
      ELSE 'recruitment.admin_retention_candidates_with_source(text,bigint,integer,bigint,integer)' END AS signature
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a
    JOIN pg_roles r ON r.oid=a.grantee
    WHERE p.oid IN ('recruitment.admin_retention_candidates(text,bigint,integer,bigint,integer)'::regprocedure,
                    'recruitment.retention_candidate_since(bigint,bigint)'::regprocedure)
      AND a.privilege_type='EXECUTE' AND a.grantee<>p.proowner
  LOOP
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I',grant_target.signature,grant_target.rolname);
  END LOOP;
END
$$;

COMMIT;
