-- Apply only to the independent erasure login after migration 0009.
SET search_path TO recruitment, pg_catalog;
GRANT USAGE ON SCHEMA recruitment TO :"erasure_role";
GRANT SELECT ON data_erasure_requests, candidates, applications, candidate_identity_keys, resumes,
  candidate_processing_records, candidate_sources, candidate_merge_events, intake_batches, intake_files,
  evaluation_runs, job_versions, evidence_items, application_requirement_assessments, evaluation_dimension_scores,
  evaluation_reviews, evaluation_review_scores, routing_decisions, application_decisions, recommendation_items,
  verification_requests, verification_responses, communication_threads, communication_messages,
  outbound_actions, agent_tasks, agent_task_steps, audit_logs, hr_command_receipts TO :"erasure_role";
GRANT DELETE ON candidate_identity_keys TO :"erasure_role";
GRANT UPDATE (status,completed_at,result_summary,reason,object_manifest) ON data_erasure_requests TO :"erasure_role";
GRANT UPDATE (display_name,erasure_started_at) ON candidates TO :"erasure_role";
GRANT UPDATE (withdrawn_at,erasure_started_at,revision) ON applications TO :"erasure_role";
GRANT UPDATE (object_key,content_digest) ON resumes TO :"erasure_role";
GRANT UPDATE (parsed_object_key) ON candidate_processing_records TO :"erasure_role";
GRANT UPDATE (submission_key) ON candidate_sources TO :"erasure_role";
GRANT UPDATE (reason) ON candidate_merge_events TO :"erasure_role";
GRANT UPDATE (actor_subject,contact) ON intake_batches TO :"erasure_role";
GRANT UPDATE (filename,digest) ON intake_files TO :"erasure_role";
GRANT UPDATE (status,worker_lease,leased_until,retry_after,error_code,finished_at,input_snapshot,output_object_key,artifact_leases)
  ON evaluation_runs TO :"erasure_role";
GRANT UPDATE (excerpt,locator) ON evidence_items TO :"erasure_role";
GRANT UPDATE (reason) ON application_requirement_assessments, evaluation_reviews, evaluation_review_scores,
  routing_decisions, application_decisions TO :"erasure_role";
GRANT UPDATE (rationale,strengths,limitations) ON evaluation_dimension_scores TO :"erasure_role";
GRANT UPDATE (report) ON recommendation_items TO :"erasure_role";
GRANT UPDATE (status,question,resolution_note) ON verification_requests TO :"erasure_role";
GRANT UPDATE (response) ON verification_responses TO :"erasure_role";
GRANT UPDATE (mode,revision) ON communication_threads TO :"erasure_role";
GRANT UPDATE (body_object_key,payload_fingerprint) ON communication_messages TO :"erasure_role";
GRANT UPDATE (status,recipient,body) ON outbound_actions TO :"erasure_role";
GRANT UPDATE (status,generation,lease_id,leased_until,retry_after,error_code,input_payload) ON agent_tasks TO :"erasure_role";
GRANT UPDATE (status,output_ref,next_retry_at) ON agent_task_steps TO :"erasure_role";
GRANT UPDATE (reason,before_values,after_values), INSERT ON audit_logs TO :"erasure_role";
GRANT UPDATE (result) ON hr_command_receipts TO :"erasure_role";
GRANT EXECUTE ON FUNCTION retention_candidate_since(bigint,bigint),retention_candidate_eligibility(bigint,bigint),
  unlinked_model_artifacts(text[]) TO :"erasure_role";
