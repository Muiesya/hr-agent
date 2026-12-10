BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE data_erasure_requests
  ADD COLUMN job_id bigint,
  ADD COLUMN requested_by bigint,
  ADD COLUMN reason text,
  ADD COLUMN request_key text,
  ADD COLUMN request_fingerprint text,
  ADD COLUMN object_manifest jsonb CHECK (object_manifest IS NULL OR jsonb_typeof(object_manifest)='object'),
  ADD FOREIGN KEY (org_id, job_id) REFERENCES jobs,
  ADD FOREIGN KEY (org_id, requested_by) REFERENCES org_memberships,
  ADD UNIQUE (org_id, candidate_id, request_key),
  ADD CHECK (num_nonnulls(job_id, requested_by, reason, request_key, request_fingerprint) = 0 OR
    (num_nonnulls(job_id, requested_by, reason, request_key, request_fingerprint) = 5
     AND length(reason) <= 2000 AND reason ~ '[^[:space:]]'));

ALTER TABLE candidates ADD COLUMN erasure_started_at timestamptz;
ALTER TABLE applications ADD COLUMN erasure_started_at timestamptz;
ALTER TABLE evaluation_runs ADD COLUMN artifact_leases uuid[] NOT NULL DEFAULT '{}';

CREATE FUNCTION erasure_job_actor(subject text, wanted_org bigint, wanted_job bigint)
RETURNS TABLE (user_id bigint, role text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, recruitment AS $$
  SELECT m.user_id,m.role FROM recruitment.org_memberships m
  JOIN recruitment.job_hr_grants g ON (g.org_id,g.user_id)=(m.org_id,m.user_id)
  JOIN recruitment.users u ON u.id=m.user_id
  WHERE m.org_id=wanted_org AND wanted_org=recruitment.request_org_id() AND g.job_id=wanted_job
    AND u.subject_id=subject AND m.active AND m.role IN ('hr','admin')
$$;
REVOKE ALL ON FUNCTION erasure_job_actor(text,bigint,bigint) FROM PUBLIC;

CREATE FUNCTION record_evaluation_artifact_lease() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE artifact uuid;
BEGIN
  artifact := coalesce(NEW.worker_lease, OLD.worker_lease);
  IF NOT artifact = ANY(NEW.artifact_leases) THEN
    NEW.artifact_leases := array_append(NEW.artifact_leases, artifact);
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER artifact_lease BEFORE UPDATE OF worker_lease ON evaluation_runs
FOR EACH ROW WHEN (OLD.worker_lease IS DISTINCT FROM NEW.worker_lease)
EXECUTE FUNCTION record_evaluation_artifact_lease();

-- This exception to the historical update guards only accepts the prescribed redaction.
-- The operator's column grants and the running request are both required.
CREATE FUNCTION is_erasure_redaction(target text, old_row jsonb, new_row jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, recruitment AS $$
DECLARE expected jsonb;
BEGIN
  IF nullif(current_setting('hr_agent.erasure_request_id', true), '') IS NULL
     OR NOT has_table_privilege(current_user, 'recruitment.candidate_identity_keys', 'DELETE') THEN
    RETURN false;
  END IF;
  IF NOT EXISTS (SELECT FROM recruitment.data_erasure_requests
                 WHERE org_id=recruitment.request_org_id() AND org_id=(old_row->>'org_id')::bigint
                   AND id::text=current_setting('hr_agent.erasure_request_id') AND status='running') THEN
    RETURN false;
  END IF;
  IF target='resumes' THEN
    IF NOT EXISTS (SELECT FROM recruitment.candidates WHERE (org_id,id)=
                   ((old_row->>'org_id')::bigint,(old_row->>'candidate_id')::bigint)
                   AND erasure_started_at IS NOT NULL) THEN
      RETURN false;
    END IF;
  ELSIF target='outbound_actions' THEN
    IF NOT EXISTS (SELECT FROM recruitment.applications a JOIN recruitment.communication_threads t
                   ON (a.org_id,a.id)=(t.org_id,t.application_id)
                   WHERE (t.org_id,t.id)=((old_row->>'org_id')::bigint,(old_row->>'thread_id')::bigint)
                   AND a.erasure_started_at IS NOT NULL) THEN
      RETURN false;
    END IF;
  ELSIF NOT EXISTS (SELECT FROM recruitment.applications WHERE org_id=(old_row->>'org_id')::bigint
                    AND id::text=CASE WHEN target='audit_logs' AND old_row->>'object_type'='application'
                                      THEN old_row->>'object_ref' ELSE old_row->>'application_id' END
                    AND erasure_started_at IS NOT NULL) THEN
    RETURN false;
  END IF;
  expected := CASE target
    WHEN 'resumes' THEN jsonb_build_object('object_key','erased:' || (old_row->>'id'),'content_digest','erased')
    WHEN 'verification_responses' THEN '{"response":"erased"}'::jsonb
    WHEN 'evidence_items' THEN '{"excerpt":"erased","locator":{"erased":true}}'::jsonb
    WHEN 'evaluation_runs' THEN jsonb_build_object('output_object_key',NULL,'artifact_leases','[]'::jsonb,
       'input_snapshot',(old_row->'input_snapshot') || '{"evidence":[]}'::jsonb)
    WHEN 'evaluation_dimension_scores' THEN '{"rationale":"erased","strengths":null,"limitations":null}'::jsonb
    WHEN 'application_requirement_assessments' THEN '{"reason":"erased"}'::jsonb
    WHEN 'evaluation_reviews' THEN '{"reason":"erased"}'::jsonb
    WHEN 'evaluation_review_scores' THEN '{"reason":"erased"}'::jsonb
    WHEN 'routing_decisions' THEN '{"reason":"erased"}'::jsonb
    WHEN 'application_decisions' THEN '{"reason":"erased"}'::jsonb
    WHEN 'recommendation_items' THEN jsonb_build_object('report',jsonb_build_object(
       'candidateId',old_row #> '{report,candidateId}','ranking',old_row #> '{report,ranking}','erased',true))
    WHEN 'outbound_actions' THEN '{"recipient":"erased@example.invalid","body":"erased"}'::jsonb
    WHEN 'audit_logs' THEN '{"reason":"erased","before_values":null,"after_values":null}'::jsonb
  END;
  RETURN expected IS NOT NULL AND new_row = old_row || expected;
END;
$$;

DO $$
DECLARE guard record;
BEGIN
  FOR guard IN SELECT * FROM (VALUES
    ('resumes','stable_resume','reject_update',false),
    ('verification_responses','stable_response','reject_update',false),
    ('evidence_items','stable_evidence','reject_update',false),
    ('evaluation_runs','evaluation_snapshot','require_published_evaluation_version',true),
    ('application_requirement_assessments','freeze_requirement_assessment','freeze_evaluation_item',true),
    ('evaluation_dimension_scores','freeze_dimension_score','freeze_evaluation_item',true),
    ('evaluation_reviews','stable_review','reject_update',false),
    ('evaluation_review_scores','stable_review_score','reject_update',false),
    ('routing_decisions','stable_route','reject_update',false),
    ('application_decisions','stable_decision','reject_update',false),
    ('recommendation_items','stable_report','reject_update',false),
    ('outbound_actions','outbound_state_guard','guard_outbound_action',true),
    ('audit_logs','stable_audit','reject_update',false)
  ) AS t(table_name,trigger_name,function_name,also_insert)
  LOOP
    EXECUTE format('DROP TRIGGER %I ON recruitment.%I',guard.trigger_name,guard.table_name);
    IF guard.also_insert THEN
      EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON recruitment.%I FOR EACH ROW EXECUTE FUNCTION recruitment.%I()',
                     guard.trigger_name || '_insert',guard.table_name,guard.function_name);
    END IF;
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON recruitment.%I FOR EACH ROW '
        'WHEN (NOT recruitment.is_erasure_redaction(%L,to_jsonb(OLD),to_jsonb(NEW))) '
        'EXECUTE FUNCTION recruitment.%I()',guard.trigger_name,guard.table_name,guard.table_name,guard.function_name);
  END LOOP;
END;
$$;

CREATE FUNCTION block_erased_application_work() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, recruitment AS $$
DECLARE application_key bigint;
DECLARE erased timestamptz;
BEGIN
  IF TG_TABLE_NAME='outbound_actions' THEN
    SELECT application_id INTO application_key FROM communication_threads WHERE (org_id,id)=(NEW.org_id,NEW.thread_id);
  ELSE
    application_key := NEW.application_id;
  END IF;
  SELECT erasure_started_at INTO erased FROM applications WHERE (org_id,id)=(NEW.org_id,application_key) FOR UPDATE;
  IF erased IS NOT NULL THEN
    IF TG_TABLE_NAME='agent_tasks' THEN
      IF NEW.kind='screen' THEN
        RETURN NULL;
      END IF;
    END IF;
    RAISE EXCEPTION 'application data erasure is in progress or completed' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER zz_erasure_outbound_guard BEFORE INSERT ON outbound_actions
FOR EACH ROW EXECUTE FUNCTION block_erased_application_work();
CREATE TRIGGER erasure_task_guard BEFORE INSERT ON agent_tasks
FOR EACH ROW EXECUTE FUNCTION block_erased_application_work();

COMMIT;
