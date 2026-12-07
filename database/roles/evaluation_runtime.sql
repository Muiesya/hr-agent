-- Add to the runtime role after applying 0003_evaluation.sql.
SET search_path TO recruitment, pg_catalog;
GRANT SELECT ON job_versions, job_requirements, job_evaluation_dimensions,
  verification_requests, verification_responses, candidate_processing_records, evidence_items,
  evaluation_runs, application_requirement_assessments, requirement_evidence,
  evaluation_dimension_scores, evaluation_dimension_evidence TO :"intake_role";
GRANT INSERT ON evidence_items, evaluation_runs, application_requirement_assessments,
  requirement_evidence, evaluation_dimension_scores, evaluation_dimension_evidence TO :"intake_role";
GRANT UPDATE (revision) ON applications TO :"intake_role";
GRANT UPDATE (status, worker_lease, leased_until, attempts, output_object_key, finished_at, retry_after, error_code)
  ON evaluation_runs TO :"intake_role";
