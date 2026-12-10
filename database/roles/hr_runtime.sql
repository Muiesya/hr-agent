-- Add to the runtime role after applying 0009_erasure_workflow.sql.
SET search_path TO recruitment, pg_catalog;
GRANT SELECT, INSERT ON evaluation_reviews, evaluation_review_scores, recommendation_batches,
  recommendation_items, application_decisions, audit_logs TO :"intake_role";
GRANT INSERT ON hr_feedback_events TO :"intake_role";
GRANT SELECT ON hr_preference_profiles, hr_preference_weights TO :"intake_role";
GRANT UPDATE (withdrawn_at, withdrawal_key, withdrawal_fingerprint, revision)
  ON applications TO :"intake_role";
-- Evaluation grants evidence SELECT/INSERT and request/response SELECT. Routing grants status UPDATE.
GRANT UPDATE (resolution_note, resolved_at, resolved_by) ON verification_requests TO :"intake_role";
GRANT SELECT, INSERT ON hr_command_receipts TO :"intake_role";
GRANT SELECT (org_id,id,job_id,candidate_id,requested_by,status,requested_at,completed_at,result_summary,request_key,request_fingerprint)
  ON data_erasure_requests TO :"intake_role";
GRANT INSERT (org_id,job_id,candidate_id,requested_by,reason,request_key,request_fingerprint)
  ON data_erasure_requests TO :"intake_role";
GRANT EXECUTE ON FUNCTION erasure_job_actor(text,bigint,bigint) TO :"intake_role";
